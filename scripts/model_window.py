"""Local-only configuration window. Never puts model credentials in the browser or Unity."""
import asyncio
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.parse import urlsplit

import local_services
import model_session as local

PAPER = "#fcf9f4"
INK = "#312937"
WINE = "#893c52"
MUTED = "#735f65"
GREEN = "#236459"
FONT = "Microsoft YaHei UI"
OUTPUT = {"JSON 对象": "json_object", "流式对话 SSE": "live", "严格 JSON Schema": "json_schema", "纯文本 JSON": "text"}


class Window:
    def __init__(self, root, restore=True):
        self.root = root
        self.queue = queue.Queue()
        self.session = None
        self.services = local_services.Services()
        self.mic = tk.BooleanVar(value=True)
        self.audio = tk.BooleanVar(value=True)
        self.azure = "--azure-voice" in sys.argv
        self.busy = False
        root.title("以寧  ·  模型连接")
        root.configure(bg=PAPER)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.option_add("*Font", (FONT, 10))
        root.option_add("*TCombobox*Listbox.font", (FONT, 10))
        self.form = tk.Frame(root, bg=PAPER)
        self.form.pack(padx=30, pady=12, fill="both", expand=True)
        self.base = tk.StringVar(value="https://api.openai.com/v1")
        self.model = tk.StringVar()
        self.key = tk.StringVar()
        self.output = tk.StringVar(value=next(iter(OUTPUT)))
        self.save = tk.BooleanVar()
        self.notes = tk.BooleanVar()
        self.old = tk.BooleanVar()
        self.legacy = tk.BooleanVar()
        self.effort = tk.StringVar(value="")
        self.fields = []
        self.status = tk.StringVar(value="尚未连接。测试使用虚构玩家与示例记忆，通常调用三次模型。")
        self.label("EVER  WITH  YOU     /     沈以寧", 9, WINE, True)
        self.label("连接对话模型", 20, INK, True).pack_configure(pady=(3, 2))
        self.label("OpenAI 兼容接口   ·   Chat Completions", 10, MUTED)
        self.line()
        self.entry("Base URL", self.base)
        self.entry("模型 ID", self.model)
        self.entry("API Key", self.key, secret=True)
        self.base.trace_add("write", self.endpoint_changed)
        row = self.row()
        self.caption(row, "输出格式")
        menu = ttk.Combobox(row, textvariable=self.output, values=list(OUTPUT), width=19,
                            state="readonly", font=(FONT, 10))
        menu.pack(side="left", ipady=3)
        self.fields.append(menu)
        self.checkbox(row, "旧版 max_tokens", self.legacy).pack(side="right")
        row = self.row()
        self.caption(row, "流式推理参数")
        effort = ttk.Combobox(row, textvariable=self.effort, values=("", "none", "disabled"),
                              width=11, state="readonly", font=(FONT, 10))
        effort.pack(side="left")
        self.fields.append(effort)
        self.label("空白沿用服务默认值。none 用于 reasoning_effort，disabled 用于 thinking.type。", 9, MUTED)
        self.checkbox(self.form, "用 Windows 当前账户加密保存连接资料（含密钥）", self.save).pack(anchor="w", pady=(7, 0))
        self.clear_btn = self.button(self.form, "清除本机连接资料", self.clear, quiet=True)
        self.clear_btn.pack(anchor="w", pady=(3, 0))
        self.line()
        voices = self.row()
        self.checkbox(voices, "按住 V 说话 · 本地 Whisper", self.mic).pack(side="left")
        self.checkbox(voices, "Azure 云端朗读" if self.azure else "本地语音 · 离线", self.audio).pack(side="right")
        self.label("记忆与存档", 11, INK, True)
        self.checkbox(self.form, "沿用桌面版玩家存档（默认使用独立的模型存档）", self.old).pack(anchor="w")
        self.checkbox(self.form, "允许跨约会保存生活原话摘录和角色对它的推测、打算", self.notes).pack(anchor="w")
        self.label("游玩时，所选服务会收到玩家本轮输入、近期对话与记忆、\n角色定稿、场景与心理状态。流式模式分句核验，续句和纠错会额外调用，远端可能计费。", 9, MUTED).pack_configure(pady=(8, 10))
        area = tk.Label(self.form, bg="#f1e8e5", fg=INK, textvariable=self.status,
                        anchor="w", justify="left", padx=13, pady=9, height=3, width=58,
                        wraplength=500, font=(FONT, 10))
        area.pack(fill="x", pady=(2, 12))
        buttons = self.row()
        self.test_btn = self.button(buttons, "测试连接", self.test)
        self.test_btn.pack(side="left")
        self.stop_btn = self.button(buttons, "停止服务", self.stop)
        self.stop_btn.pack(side="left", padx=9)
        self.start_btn = self.button(buttons, "启动模型与游戏", self.start, primary=True)
        self.start_btn.pack(side="right")
        if restore:
            try:
                saved = local.PROFILE.exists()
                cfg = local.load() if saved else local_services.defaults()
                if not cfg:
                    cfg = dict(url=self.base.get(), model="", key="", output="json_object", legacy_limit=False)
                self.base.set(cfg["url"])
                self.model.set(cfg["model"])
                self.output.set(next(k for k, v in OUTPUT.items() if v == cfg["output"]))
                self.legacy.set(cfg["legacy_limit"])
                self.effort.set(cfg.get("effort", ""))
                self.key.set(cfg["key"])
                self.save.set(saved)
                if self.model.get():
                    self.status.set("已读取当前账户的连接资料。" if saved else "已加载本机配置。点击测试会使用虚构玩家，通常调用三次模型。")
            except (OSError, KeyError, StopIteration, ValueError, TypeError):
                self.status.set("无法读取旧连接资料，请重新输入。")
        self.lock(False)
        root.update_idletasks()
        area.configure(wraplength=area.winfo_width() - 30)
        root.after(100, self.poll)

    def label(self, text, size, color, bold=False):
        label = tk.Label(self.form, text=text, fg=color, bg=PAPER, anchor="w", justify="left",
                         font=(FONT, size, "bold" if bold else "normal"))
        label.pack(anchor="w")
        return label

    def line(self):
        tk.Frame(self.form, height=1, bg="#e3d6d1").pack(fill="x", pady=6)

    def row(self):
        row = tk.Frame(self.form, bg=PAPER)
        row.pack(fill="x", pady=2)
        return row

    def caption(self, row, text):
        tk.Label(row, text=text, width=11, font=(FONT, 10, "bold"), anchor="w", fg=INK,
                 bg=PAPER).pack(side="left")

    def entry(self, text, variable, secret=False):
        row = self.row()
        self.caption(row, text)
        entry = tk.Entry(row, textvariable=variable, width=45, show="●" if secret else "",
                         font=("Consolas", 11), relief="flat", highlightthickness=1,
                         fg=INK, highlightbackground="#d9ccc7", highlightcolor=WINE)
        entry.pack(side="left", fill="x", ipady=6, expand=True)
        self.fields.append(entry)

    def checkbox(self, parent, text, variable):
        control = tk.Checkbutton(parent, text=text, variable=variable, bg=PAPER, fg=INK,
                                 selectcolor="white", activebackground=PAPER, anchor="w", cursor="hand2")
        self.fields.append(control)
        return control

    @staticmethod
    def button(parent, text, command, primary=False, quiet=False):
        return tk.Button(parent, text=text, command=command, relief="flat", bd=0, cursor="hand2",
                         font=(FONT, 9 if quiet else 10, "normal" if quiet else "bold"),
                         fg="white" if primary else WINE, bg=WINE if primary else PAPER if quiet else "#efe5e3",
                         activebackground="#f6dadd", padx=4 if quiet else 15, pady=2 if quiet else 9)

    def endpoint_changed(self, *_):
        if self.key.get():
            self.key.set("")
            self.status.set("地址已变更。请重新输入对应的密钥。")

    def lock(self, busy):
        self.busy = busy
        locked = busy or self.session is not None
        for control in self.fields + [self.test_btn, self.clear_btn, self.start_btn]:
            control.configure(state="disabled" if locked else "readonly" if isinstance(control, ttk.Combobox) else "normal")
        self.stop_btn.configure(state="normal" if (self.session or self.services.children) and not busy else "disabled")

    def clear(self):
        try:
            local.PROFILE.unlink(missing_ok=True)
            self.key.set("")
            self.save.set(False)
            self.status.set("已移除本机保存的连接文件并清空密钥，游戏存档保留。")
        except OSError:
            self.status.set("无法删除本机连接文件，请检查文件权限。")

    def configure(self):
        cfg = dict(url=self.base.get().strip(), model=self.model.get().strip(), key=self.key.get().strip(),
                   output=OUTPUT[self.output.get()], legacy_limit=self.legacy.get(), effort=self.effort.get())
        try:
            provider = local.ChatProvider(**cfg, notes=self.notes.get())
        except ValueError:
            self.status.set("请检查地址、模型 ID 和密钥。远端只允许 HTTPS，本机可用 HTTP。")
            return
        if not cfg["key"] and urlsplit(provider.url).hostname not in ("localhost", "127.0.0.1", "::1"):
            self.status.set("请输入 API Key。使用本机模型可以留空。")
            return
        try:
            if self.save.get():
                local.save(cfg)
            elif local.PROFILE.exists():
                local.PROFILE.unlink()
        except OSError:
            self.status.set("无法更新加密连接资料。请检查 Windows 账户和文件权限。")
            return
        return provider

    def background(self, job, message):
        self.lock(True)
        self.status.set(message)

        def run():
            try:
                result = job()
            except local_services.ServiceError as exc:
                result = (None, str(exc))
            except Exception:
                result = (None, "操作失败。请核对接口和配置，未记录任何密钥。")
            self.queue.put(result)

        threading.Thread(target=run, daemon=True).start()

    def test(self):
        provider = self.configure()
        if provider:
            def check():
                self.services.model(provider)
                ok, detail = asyncio.run(local.probe(provider))
                return None, ("通过 · " if ok else "未通过 · ") + detail
            self.background(check, f"正在测试示例记忆，模型最多等待 {provider.budget} 秒…")

    def start(self):
        if not local.PLAYER.is_file():
            self.status.set("尚未构建 Windows 客户端。请先运行 scripts\\unity.ps1 build。")
            return
        provider = self.configure()
        if not provider:
            return
        path = local.ROOT / ("runtime/local.sqlite3" if self.old.get() else "runtime/chat.sqlite3")
        host = urlsplit(provider.url).hostname
        if not messagebox.askokcancel("开始约会", f"将使用 {host} 的模型与 {path.name} 存档。"
                                      "\n游戏会发送对话、相关记忆、角色资料和场景状态。\n约会中停顿时也会主动调用模型，可能计费。允许继续？", parent=self.root):
            return

        mic, audio = self.mic.get(), self.audio.get()
        flags = [arg for arg in sys.argv if arg in ("--xr", "--xr-sim", "--stick-travel")]
        flags.append("--whisper" if mic else "--no-mic")
        if audio:
            flags.append("--azure-voice" if self.azure else "--local-voice")
        else:
            flags.append("--subtitles")

        def launch():
            self.services.model(provider)
            if mic:
                self.services.speech()
            service = local.Session(provider, path, local_voice=audio and not self.azure)
            try:
                service.start()
            except OSError:
                return None, "无法启动服务。请检查 8765 端口是否已有 Agent 占用。"
            try:
                local.play(flags)
            except OSError:
                service.stop()
                return None, "无法打开游戏。请检查 Windows 构建。"
            tip = "按住 V 说话，松开校对后发送，也可按 T 打字。" if mic else "按 T 打字。"
            return service, f"服务已启动 · {host} · {path.name}\n请保留本窗口。{tip}"

        self.background(launch, "正在启动本机 Agent 和 Windows 游戏…")

    def poll(self):
        try:
            self.session, detail = self.queue.get_nowait()
            self.status.set(detail)
            self.lock(False)
        except queue.Empty:
            if self.session and not self.session.thread.is_alive():
                self.session = None
                self.status.set("本机 Agent 已退出。")
                self.lock(False)
        self.root.after(100, self.poll)

    def stop(self):
        if self.session:
            self.session.stop()
            self.session = None
        self.services.stop()
        self.status.set("已停止本窗口启动的服务。")
        self.lock(False)

    def close(self):
        if self.busy:
            self.status.set("正在启动或测试，结束后会自动关闭。")
            self.root.after(400, self.close)
            return
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    Window(root)
    root.mainloop()
