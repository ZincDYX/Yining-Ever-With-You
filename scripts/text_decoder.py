"""Optional single-worker CUDA decode for the text backbone of Qwen3.5.

No model weights, endpoints or deployment defaults. Call from a serial worker
after loading an eval-mode BF16 model. Prefill stays in Transformers. Capture
only one fixed-shape greedy decode step per batch size. All model parameters
and token selection remain unchanged.
"""


class TextDecoder:
    def __init__(self, model, tokenizer, capacity=2048):
        import torch
        self.model = model
        self.text = model.model.language_model
        self.tokenizer = tokenizer
        self.capacity = capacity
        self.steps = {}
        self.stream = torch.cuda.Stream()
        end = model.generation_config.eos_token_id
        self.eos = set(end if isinstance(end, list) else [end])
        self.eos.add(tokenizer.eos_token_id)

    def __call__(self, batch, limit):
        import torch
        ids, mask = batch.input_ids, batch.attention_mask
        batch_size, width = ids.shape
        if width + limit > self.capacity or limit < 1 or batch_size > 6:
            raise ValueError("unsupported decode dimensions")
        self.stream.wait_stream(torch.cuda.current_stream())
        with torch.inference_mode(), torch.cuda.stream(self.stream):
            positions = (mask.long().cumsum(-1) - 1).masked_fill(mask == 0, 1)
            result = self.text(input_ids=ids, attention_mask=mask, position_ids=positions,
                               use_cache=True, return_dict=True)
            token = self.model.lm_head(result.last_hidden_state[:, -1:]).argmax(-1)
            tokens = [[] for _ in range(batch_size)]
            alive = set(range(batch_size))
            step = None
            for index in range(limit):
                for row, value in enumerate(token.flatten().tolist()):
                    if value in self.eos:
                        alive.discard(row)
                    if row in alive:
                        tokens[row].append(value)
                if not alive or index == limit - 1:
                    break
                if step is None:
                    if batch_size not in self.steps:
                        self.steps[batch_size] = _Step(self, result.past_key_values, mask, token)
                    step = self.steps[batch_size]
                    step.reset(result.past_key_values, mask, token)
                step.graph.replay()
                token = step.token
            return [self.tokenizer.decode(ids, skip_special_tokens=True).strip() for ids in tokens]


class _Step:
    def __init__(self, decoder, cache, mask, token):
        import torch
        from transformers import StaticCache
        self.cache = StaticCache(config=decoder.text.config, max_cache_len=decoder.capacity)
        self.token = token.clone()
        self.pos = torch.empty_like(token)
        self.valid = torch.zeros((mask.shape[0], 1, 1, decoder.capacity), dtype=torch.bool, device=mask.device)
        self.column = torch.zeros(1, dtype=torch.long, device=mask.device)
        self.graph = torch.cuda.CUDAGraph()

        def advance():
            self.valid.index_fill_(3, self.column, True)
            text = decoder.text
            hidden = text.embed_tokens(self.token)
            rotary = text.rotary_emb(hidden, self.pos.unsqueeze(0).expand(3, -1, -1))
            for layer, kind in zip(text.layers, text.config.layer_types, strict=True):
                hidden = layer(hidden, position_embeddings=rotary,
                               attention_mask=self.valid if kind == "full_attention" else None,
                               position_ids=self.pos, past_key_values=self.cache, use_cache=True)
            self.token.copy_(decoder.model.lm_head(text.norm(hidden)).argmax(-1))
            self.column.add_(1)
            self.pos.add_(1)

        for _ in range(2):
            self.reset(cache, mask, token)
            advance()
        self.reset(cache, mask, token)
        # The unfused recurrent kernel creates scratch buffers on the default
        # device. Construct them directly on CUDA to avoid a host copy in capture.
        with torch.cuda.graph(self.graph, stream=decoder.stream), torch.device(self.token.device):
            advance()

    def reset(self, cache, mask, token):
        width = mask.shape[1]
        self.valid.zero_()
        self.valid[:, 0, 0, :width].copy_(mask)
        self.column.fill_(width)
        self.token.copy_(token)
        self.pos.copy_(mask.sum(-1, keepdim=True))
        # Never share history across invocations, including convolution and
        # recurrent states. Copy into graph-owned addresses, never rebind them.
        for src, dst in zip(cache.layers, self.cache.layers, strict=True):
            if hasattr(src, "conv_states"):
                dst.has_previous_state = False
                dst.update_conv_state(src.conv_states)
                dst.update_recurrent_state(src.recurrent_states)
            else:
                if not dst.is_initialized:
                    dst.lazy_initialization(src.keys, src.values)
                dst.cumulative_length.fill_(width)
                dst.keys.zero_()
                dst.values.zero_()
                dst.keys[..., :width, :].copy_(src.keys)
                dst.values[..., :width, :].copy_(src.values)
