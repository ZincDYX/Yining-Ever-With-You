"""Loopback HTTP service factory used by Uvicorn and isolated integration tests."""

from contextlib import AsyncExitStack, asynccontextmanager
import json
import os
import sqlite3
from threading import BoundedSemaphore
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .contracts import (ACTIONS, ROOT, ActionResult, Data, Id, Receipt, Session,
                        Text, TurnPlan, TurnRequest)
from .coordinator import Coordinator, scrub
from .memory import MemoryStore
from .psychology.service import verified_records
from .providers import configured_provider
from . import dates, speech, save_library
from .psychology import snapshots, insight
from .contracts import Presentation
from .story import ACTIVE, DateCommand, DateView, Heard, parse_content


class Edit(Data):
    value: Text


class ClientTimings(Session):
    """Durations only. Missing milestones are -1, including interrupted playback."""
    turn_id: Id
    recognition_ms: int = Field(ge=-1, le=600000, strict=True)
    queue_ms: int = Field(ge=-1, le=600000, strict=True)
    reaction_ms: int = Field(ge=-1, le=600000, strict=True)
    subtitle_ms: int = Field(ge=-1, le=600000, strict=True)
    playback_ms: int = Field(ge=-1, le=600000, strict=True)
    complete_ms: int = Field(ge=0, le=600000, strict=True)
    interrupted: bool = Field(strict=True)


class LocalSpeech(Data):
    text: Text
    locale: Literal["zh-CN"]
    tone: Id = "gentle"
    rate: float = Field(default=1, ge=.5, le=2)
    pitch: float = Field(default=1, ge=.5, le=2)


class LocalStream(StreamingResponse):
    """Transfer the single synthesizer lease to the response until EOF or disconnect."""

    def __init__(self, first, chunks, lease, engine):
        self.lease = lease
        self.chunks = chunks
        super().__init__(speech.frames(first, chunks), media_type="application/x-yining-pcm",
                         headers={"X-Yining-Voice": engine})

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                if hasattr(self.chunks, "close"):
                    self.chunks.close()
            finally:
                self.lease.release()


class Clear(Data):
    profile_id: Id
    confirm: Literal[True]


def create_app(path=None, mode="FullSystem", source="unity", provider=None, clock=None, local_voice=None):
    """Use a separate SQLite file for each benchmark mode and never a player save."""
    if mode not in ("FullSystem", "StructuredMemory", "NaiveMemory", "NoMemory"):
        raise ValueError("unknown_mode")
    if source not in ("unity", "mock_world", "cli"):
        raise ValueError("unknown_source")
    selected = provider or configured_provider()
    path = path or os.getenv("YINING_DB") or ROOT / "runtime/chat.sqlite3"
    store = MemoryStore(path, clock)
    core = Coordinator(store, selected, mode, source)
    library = save_library.SaveLibrary(core, path)

    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as stack:
            if getattr(selected, "connections", None):
                await stack.enter_async_context(selected.connections())
            stack.callback(library.close)
            if core.preview:
                stack.callback(core.preview.close)
            if core.review_enabled:
                from .deferred import worker
                await stack.enter_async_context(worker(library))
            yield

    app = FastAPI(title="Yining", version="1.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    app.state.core = core
    voice = BoundedSemaphore(1)
    # Report the opt-in setting shared by this process and its speech endpoint.
    # Installed voices are checked separately, at synthesis time.
    local_voice_enabled = (os.name == "nt" or speech.installed()) and (
        os.getenv("YINING_LOCAL_VOICE") == "1" if local_voice is None else local_voice)

    require_directed = bool(getattr(selected, "require_directed_voice", False))
    stream_preview = (getattr(selected, "local_stream_preview", False)
                      and getattr(selected, "output", None) == "live"
                      and callable(getattr(selected, "speech_streamer", None)))
    priority = None
    hook = getattr(selected, "set_voice_priority", None)
    # An ordinary launcher can yield its own new submissions. Only the owner
    # of a colocated inference scheduler can pause already accepted work.
    shared = stream_preview and os.getenv("YINING_SHARED_VOICE_GPU") == "1"
    if local_voice_enabled and require_directed and (callable(hook) or shared):
        from .provider_capacity import capacity
        from .voice_priority import VoicePriority
        priority = VoicePriority(hook if callable(hook) else None)
        capacity(selected).voice_priority = priority
    if local_voice_enabled and require_directed and stream_preview:
        from .preview import DirectedPreview
        core.preview = DirectedPreview(selected.speech_streamer, priority=priority)
    if local_voice_enabled and not require_directed and speech.installed():
        speech.preload()
        if (getattr(selected, "output", None) == "live"
                and not getattr(selected, "speech_streamer", None)
                and not getattr(selected, "speech_renderer", None)):
            from .preview import SpeechPreview
            core.preview = SpeechPreview()

    @app.post("/v1/speech")
    def speak(body: LocalSpeech, request: Request):
        """Synthesize locally when explicitly enabled on Windows. No uploaded audio."""
        if not local_voice_enabled:
            raise HTTPException(503, "speech_disabled")
        if not voice.acquire(blocking=False):
            raise HTTPException(429, "speech_busy")
        transfer = False
        try:
            renderer = getattr(selected, "speech_renderer", None)
            streamer = getattr(selected, "speech_streamer", None)
            framed = request.headers.get("X-Yining-Frames") == "1"
            if (renderer or streamer) and os.getenv("YINING_VOICE_ENGINE") != "windows":
                try:
                    if streamer and framed:
                        ready = core.preview.take(body) if require_directed and core.preview else None
                        if ready:
                            first, chunks = ready
                        else:
                            chunks = speech.directed_chunks(streamer, body, priority=priority)
                            first = next(chunks)
                        response = LocalStream(first, chunks, voice, "directed")
                        transfer = True
                        return response
                    if renderer:
                        audio = speech.directed_voice(renderer, body)
                    else:
                        audio = speech.wav(b"".join(speech.directed_chunks(streamer, body, priority=priority)))
                    return Response(audio, media_type="audio/wav",
                                    headers={"X-Yining-Voice": "directed"})
                except (OSError, RuntimeError, ValueError, httpx.HTTPError):
                    pass
            if require_directed:
                raise HTTPException(503, "directed_voice_unavailable")
            if speech.installed():
                try:
                    ready = core.preview.take(body) if core.preview else None
                    if ready:
                        first, chunks = ready
                    else:
                        chunks = speech.render(body)
                        first = next(chunks)
                    if framed and len(list(speech.phrases(body.text))) > 1:
                        response = LocalStream(first, chunks, voice, "kokoro")
                        transfer = True
                        return response
                    return Response(speech.wav(first + b"".join(chunks)), media_type="audio/wav",
                                    headers={"X-Yining-Voice": "kokoro"})
                except speech.UNAVAILABLE:
                    # Only fall back before playback starts. Never replay a half-spoken line.
                    pass
            return Response(speech.windows_voice(body), media_type="audio/wav",
                            headers={"X-Yining-Voice": "windows"})
        except (OSError, ValueError):
            raise HTTPException(503, "speech_unavailable") from None
        finally:
            if not transfer:
                voice.release()

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.headers.get("origin"):
            return JSONResponse({"detail": "native_client_only"}, status_code=403)
        if request.method in ("POST", "PATCH"):
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 6 or int(length) > 131072:
                return JSONResponse({"detail": "length_required_or_too_large"}, status_code=413)
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "json_required"}, status_code=415)
        # Pin a validated edition for a whole request, including operations on worker threads.
        try:
            edition = parse_content((ROOT / "config/story.json").read_bytes())
        except (OSError, ValueError):
            return JSONResponse({"detail": "invalid_story_config"}, status_code=503)
        handle = ACTIVE.set(edition)
        try:
            result = await call_next(request)
        finally:
            ACTIVE.reset(handle)
        result.headers["Cache-Control"] = "no-store"
        return result

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "invalid_protocol_data"}, status_code=422)

    @app.get("/health")
    def health():
        return dict(provider=core.provider.name, mode=mode, protocol_version="1.0",
                    source=source, status="ok", local_voice_enabled=local_voice_enabled,
                    story_revision=ACTIVE.get()[0].revision, notes=bool(getattr(selected, "notes", False)),
                    output=getattr(selected, "output", "mock"),
                    flow="episodes" if getattr(selected, "episodes", False) else "classic")

    def game(request: Request):
        return library.coordinator(request.headers.get("X-Yining-Save"))

    @app.get("/v1/saves", response_model=save_library.SaveList)
    def saves(request: Request, profile_id: Id):
        slot = request.headers.get("X-Yining-Save")
        library.coordinator(slot)
        return library.listing(profile_id, slot)

    @app.get("/v1/saves/current")
    def selected_save(profile_id: Id):
        return library.monitor(profile_id)

    @app.post("/v1/saves/new", response_model=save_library.SelectedSave)
    def new_save(body: DateCommand):
        try:
            return library.create(body)
        except (OSError, sqlite3.Error, ValueError):
            raise HTTPException(409, "cannot_create_save") from None

    @app.post("/v1/saves/open", response_model=save_library.SelectedSave)
    def open_save(body: save_library.OpenSave):
        try:
            return library.select(body)
        except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError):
            raise HTTPException(409, "cannot_read_save") from None

    @app.get("/v1/dates", response_model=DateView)
    def date_view(profile_id: Id, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            return dates.snapshot(core, db, profile_id)

    @app.post("/v1/dates", response_model=DateView)
    def date_action(body: DateCommand, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            view = dates.transition(core, db, body)
            core.dialogue.forget(body.profile_id)
            return view

    @app.post("/v1/presentation")
    def presentation(body: Presentation, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            remember = core.mode == "FullSystem" and getattr(core.provider, "notes", False)
            return {"accepted": core.dialogue.working.present(body, db if remember else None)}

    @app.post("/v1/dates/heard")
    def confirm_line(body: Heard, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            return dates.heard(core, db, body)

    @app.get("/v1/capabilities")
    def capabilities():
        return dict(actions=ACTIONS.allowed, speech="client", protocol_version="1.0",
                    sensed_turn_budget_seconds=core.dialogue.sensed_budget())

    @app.post("/v1/sessions")
    def session(body: Session):
        return body

    @app.post("/v1/turns")
    async def turn(body: TurnRequest, request: Request, core: Coordinator = Depends(game)) -> TurnPlan:
        if (request.headers.get("accept") == "application/x-ndjson" and getattr(selected, "output", "") == "live"
                and mode in ("FullSystem", "NoMemory") and body.world.senses is not None and body.input.source in ("text", "asr")):
            if request.headers.get("x-yining-reaction") == "1" and getattr(selected, "episodes", False):
                from .reactions import delivery
            else:
                from .live import delivery
            plan, frames = await delivery(core, body)
            if frames is not None:
                return StreamingResponse(frames, media_type="application/x-ndjson",
                                         headers={"Cache-Control": "no-store"})
            return plan
        return await core.turn(body)

    @app.post("/v1/turns/{turn_id}/cancel")
    async def cancel(turn_id: Id, body: Session, core: Coordinator = Depends(game)):
        return core.cancel(body.profile_id, body.session_id, turn_id)

    @app.post("/v1/actions/results")
    @app.post("/v1/events")
    def result(body: ActionResult, core: Coordinator = Depends(game)) -> Receipt:
        return core.result(body)

    @app.post("/v1/client-timings")
    def client_timings(body: ClientTimings, core: Coordinator = Depends(game)):
        # A best-effort receipt can arrive after clear, save switch or replay.
        # Only annotate the original completed trace, without touching game state.
        with core.store.transaction() as db:
            args = body.profile_id, body.session_id, body.turn_id
            row = db.execute("SELECT trace FROM turns WHERE profile=? AND session=? AND turn=? "
                             "AND trace IS NOT NULL", args).fetchone()
            if not row:
                return {"accepted": False}
            trace = json.loads(row[0])
            if "client" not in trace:
                trace["client"] = body.model_dump(exclude={"profile_id", "session_id", "turn_id"})
                db.execute("UPDATE turns SET trace=? WHERE profile=? AND session=? AND turn=?",
                           (json.dumps(trace), *args))
        return {"accepted": True}

    @app.get("/v1/trace/{turn_id}")
    def trace(turn_id: Id, profile_id: Id, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            row = db.execute("SELECT trace FROM turns WHERE profile=? AND turn=?",
                             (profile_id, turn_id)).fetchone()
            if not row or not row[0]:
                raise HTTPException(404)
            data = json.loads(row[0])
            data["results"] = [r[0] for r in db.execute(
                "SELECT state FROM steps WHERE profile=? AND turn=? ORDER BY step",
                (profile_id, turn_id))]
            return data

    @app.get("/v1/state")
    def state(profile_id: Id, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            return core.psy.state(db, profile_id)

    @app.get("/v1/state/insight", response_model=insight.Insight)
    def state_insight(profile_id: Id, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            if core.mode == "NoMemory":
                return insight.describe(core.psy.updater.initial(store.now()), {})
            current = core.psy.state(db, profile_id)
            _, saved = snapshots.load(db, profile_id, snapshots.fingerprint(core.psy.updater.config))
            return insight.describe(current, saved.changes if saved else {})

    @app.get("/v1/memories")
    def memories(profile_id: Id, history: bool = False, choices: bool = False, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            items = verified_records(store.list(db, profile_id, history))
            if not choices:
                return {"items": items}
            # Keep the controller picker in sync with the same policy used by PATCH.
            return {"items": [
                {**row.model_dump(mode="json"), "choices": store.policy.values.get(row.key, [])}
                if row.kind == "preference" and row.status == "active" else row
                for row in items
            ]}

    @app.patch("/v1/memories/{memory_id}")
    def correct(memory_id: Id, profile_id: Id, body: Edit, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            try:
                change = store.correct(db, profile_id, memory_id, body.value)
            except ValueError:
                raise HTTPException(422, "invalid_correction") from None
            scrub(db, profile_id)
            core.dialogue.forget(profile_id)
            return change

    @app.delete("/v1/memories/{memory_id}")
    def delete(memory_id: Id, profile_id: Id, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            if not store.delete(db, profile_id, memory_id):
                raise HTTPException(404)
            db.execute("UPDATE dates SET phase='playing',ending='' WHERE profile=?", (profile_id,))
            scrub(db, profile_id)
            core.dialogue.forget(profile_id)
            return {"deleted": True}

    @app.post("/v1/memories/clear")
    def clear(body: Clear, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            store.clear(db, body.profile_id)
            db.execute("UPDATE dates SET phase='playing',ending='' WHERE profile=?", (body.profile_id,))
            scrub(db, body.profile_id)
            core.dialogue.forget(body.profile_id)
            return {"cleared": True}

    @app.post("/v1/profiles/reset")
    def reset(body: Clear, core: Coordinator = Depends(game)):
        store = core.store
        with store.transaction() as db:
            store.reset(db, body.profile_id)
            core.dialogue.forget(body.profile_id)
            db.execute("DELETE FROM player_identity WHERE profile=?", (body.profile_id,))
            db.execute("DELETE FROM dates WHERE profile=?", (body.profile_id,))
            db.execute("DELETE FROM turns WHERE profile=?", (body.profile_id,))
            return {"reset": True}

    return app


def server():
    return create_app(source=os.getenv("YINING_SOURCE", "unity"))
