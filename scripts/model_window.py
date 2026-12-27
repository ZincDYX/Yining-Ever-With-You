"""Local-only configuration window. Never puts model credentials in the browser or Unity."""
import asyncio
import json
import sqlite3
from contextlib import closing
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.parse import urlsplit

import local_services
import model_session as local
import qing_voice as qing
import recording_check

PAPER = "#fcf9f4"
INK = "#312937"
WINE = "#893c52"
MUTED = "#735f65"
GREEN = "#236459"
FONT = "Microsoft YaHei UI"
OUTPUT = {"流式对话 SSE": "live", "JSON 对象": "json_object", "严格 JSON Schema": "json_schema", "纯文本 JSON": "text"}


def fact_status(trace):
    """Show categories only. Never echo text, provider messages or identifiers."""
    if trace.get("source") not in ("text", "asr"):
        return ""
    error = trace.get("error", "")
    if error in {"timeout", "incomplete_response", "ConnectError", "http_400", "http_401",
                 "http_403", "http_404", "http_422", "http_429"}:
        saved = "已处理本轮输入，请勿重复提交。" if trace.get("confirmed_input") else ""
        return saved + local.message(error)
    if trace.get("flow") != "episodes":
        return ""
    parts = []
    if trace.get("response_only"):
        parts.append("仅确认了本次回应，未更新记忆或心理")
    if trace.get("error") in {"invalid_reading", "invalid_judgment"}:
        parts.append("模型结构异常，可检查流式对话与推理参数")
    if trace.get("error"):
        parts.append("台词未通过，保留已确认输入，请勿重复提交" if trace.get("confirmed_input") else "本轮未通过，未写入")
    if trace.get("incomplete_input"):
        parts.append("解读可能不完整")
    if trace.get("invalid_claims"):
        parts.append("部分事实格式异常")
    labels = {"confidence": "置信不足", "scope": "非明确陈述",
              "unbound": "未找到原文依据", "ambiguous": "归属有歧义", "unconfirmed": "未确认",
              "consent": "未授权生活摘录", "ADD": "新增", "UPDATE": "更新", "CORRECT": "更正",
              "CLARIFY": "需要澄清", "NO_OP": "未变化", "CONSENT": "未授权生活摘录"}
    codes = trace.get("claims", []) + trace.get("fact_results", [])
    if not codes and not parts:
        parts.append("未提取新事实")
    parts.extend(labels[code] for code in codes if code in labels)
    return "生活记忆 · " + "、".join(parts) if parts else ""


def latest_turn(path):
    """Read the last local result without blocking the game or creating a new DB."""
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
            row = db.execute("SELECT turn,trace FROM turns WHERE status='done' AND trace IS NOT NULL "
                             "ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                return row[0], fact_status(json.loads(row[1]))
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
        pass
    return None, ""


class Window:
    def __init__(self, root, restore=True):
        self.root = root
        self.queue = queue.Queue()
        self.progress = queue.Queue()
        self.session = None
        self.last_turn = None
        self.ticks = 0
        self.services = local_services.Services()
        self.mic = tk.BooleanVar(value=True)
        self.qing = qing.QingVoice()
        self.azure = "--azure-voice" in sys.argv
        default_voice = qing.QING if qing.installed() else qing.STANDARD
        self.voice = tk.StringVar(value=qing.AZURE if self.azure else default_voice)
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
        self.status = tk.StringVar(value="录制前建议先做预检。使用虚构数据测试一轮，可能调用模型多次并计费。")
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
        self.label("流式模式留空时，DeepSeek 官方接口自动关闭深度思考并用 max_tokens。其他服务沿用默认值。", 9, MUTED)
        self.checkbox(self.form, "用 Windows 当前账户加密保存连接资料（含密钥）", self.save).pack(anchor="w", pady=(7, 0))
        self.clear_btn = self.button(self.form, "清除本机连接资料", self.clear, quiet=True)
        self.clear_btn.pack(anchor="w", pady=(3, 0))
        self.line()
        voices = self.row()
        self.checkbox(voices, "V 语音输入", self.mic).pack(side="left")
        choices = [qing.QING, qing.STANDARD, qing.SILENT]
        if self.azure:
            choices.append(qing.AZURE)
        selector = ttk.Combobox(voices, textvariable=self.voice, values=choices,
                                width=18, state="readonly", font=(FONT, 10))
        selector.pack(side="left", padx=10)
        self.fields.append(selector)
        audition = self.button(voices, "试听晴" if qing.installed() else "安装并试听晴",
                               self.audition, quiet=True)
        audition.pack(side="right")
        self.fields.append(audition)
        self.audition_btn = audition
        self.label("记忆与存档", 11, INK, True)
        self.checkbox(self.form, "沿用桌面版玩家存档（默认使用独立的模型存档）", self.old).pack(anchor="w")
        self.checkbox(self.form, "跨约会记住人物、物品和计划（允许保存原话摘录、推测和打算）", self.notes).pack(anchor="w")
        self.label("未勾选时只保留标准偏好、关系事件和已确认的场景经历。\n模型会收到输入、近期对话、相关记忆、角色和场景状态。核验与重试可能计费。", 9, MUTED).pack_configure(pady=(8, 10))
        area = tk.Label(self.form, bg="#f1e8e5", fg=INK, textvariable=self.status,
                        anchor="w", justify="left", padx=13, pady=9, height=3, width=58,
                        wraplength=500, font=(FONT, 10))
        area.pack(fill="x", pady=(2, 12))
        buttons = self.row()
        self.test_btn = self.button(buttons, "测试连接", self.test)
        self.test_btn.pack(side="left")
        check = self.button(buttons, "录制预检", self.preflight)
        check.pack(side="left", padx=(9, 0))
        self.fields.append(check)
        self.stop_btn = self.button(buttons, "停止服务", self.stop)
        self.stop_btn.pack(side="left", padx=9)
        self.start_btn = self.button(buttons, "启动模型与游戏", self.start, primary=True)
        self.start_btn.pack(side="right")
        if restore:
            try:
                saved = local.PROFILE.exists()
                cfg = local.load() if saved else local_services.defaults()
                if not cfg:
                    cfg = dict(url=self.base.get(), model="", key="", output="live", legacy_limit=False)
                self.base.set(cfg["url"])
                self.model.set(cfg["model"])
                self.output.set(next(k for k, v in OUTPUT.items() if v == cfg["output"]))
                self.legacy.set(cfg["legacy_limit"])
                self.effort.set(cfg.get("effort", ""))
                self.key.set(cfg["key"])
                self.save.set(saved)
                if self.model.get():
                    self.status.set("已加载本机配置。录制前建议先做预检。测试使用虚构数据，可能计费。")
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
        running = self.session or self.services.children or self.qing.device
        self.stop_btn.configure(state="normal" if running and not busy else "disabled")
        self.audition_btn.configure(text="试听晴" if qing.installed() else "安装并试听晴")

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

    def preflight(self):
        if not messagebox.askokcancel(
                "录制预检", "本次用虚构偏好向所选模型发送一轮测试，可能计费。"
                "\n识别测试使用本地合成样音，不会开启麦克风或读写游戏存档。"
                "\n将试听所选本机语音，CPU 模式可能需要几分钟。", parent=self.root):
            return
        provider = self.configure()
        if provider:
            selected, mic = self.voice.get(), self.mic.get()

            def check():
                return None, recording_check.run(
                    self.services, provider, self.qing, selected, mic, self.progress.put)

            self.background(check, "正在准备录制预检…")

    def audition(self):
        setup = not qing.installed()
        if setup and not messagebox.askokcancel(
                "安装「以寧 · 晴」", "从公开来源下载 Qwen3-TTS 1.7B（约 4.54 GB）及独立运行环境。"
                "请预留约 15 GB。自动检测显卡，CPU 合成会较慢。\n试听不使用对话模型或密钥。"):
            return
        self.voice.set(qing.QING)

        def listen():
            if setup:
                qing.install(self.progress.put)
            try:
                self.qing.audition()
            except local_services.ServiceError:
                raise
            except (OSError, ValueError, RuntimeError):
                return None, "「晴」试听未完成，请检查设备、内存和安装。未切换至其他音色。"
            return None, f"{self.qing.label} · 已试听日常和冷声，启动游戏会沿用这条声线。"

        self.background(listen, "正在下载并安装「晴」，完成后自动试听…" if setup else
                        "正在本机合成日常和冷声，CPU 模式可能需要几分钟…")

    def start(self):
        selected = self.voice.get()
        if selected == qing.QING and not qing.installed():
            self.status.set("请先点「安装并试听晴」。试听不需要 API Key。")
            return
        if not recording_check.build_present(local.PLAYER):
            self.status.set(r"客户端不完整。运行 .\scripts\unity.ps1 build")
            return
        port = recording_check.agent_port()
        if not port.ok:
            self.status.set(port.detail)
            return
        build = recording_check.client(local.PLAYER, local.ROOT / "unity/Yining-Ever-With-You/Assets/Scripts")
        provider = self.configure()
        if not provider:
            return
        path = local.ROOT / ("runtime/local.sqlite3" if self.old.get() else "runtime/chat.sqlite3")
        host = urlsplit(provider.url).hostname
        warning = "" if build.ok else build.detail + "\n"
        if not messagebox.askokcancel("开始约会", warning + f"将使用 {host} 的模型与 {path.name} 存档。"
                                      "\n游戏会发送对话、相关记忆、角色资料和场景状态。\n约会中停顿时也会主动调用模型，可能计费。允许继续？", parent=self.root):
            return

        mic, audio = self.mic.get(), selected != qing.SILENT
        azure = selected == qing.AZURE
        flags = [arg for arg in sys.argv if arg in ("--xr", "--xr-sim", "--stick-travel", "--room-scale-only")]
        flags.append("--whisper" if mic else "--no-mic")
        if audio:
            flags.append("--azure-voice" if azure else "--local-voice")
        else:
            flags.append("--subtitles")

        def launch():
            if selected == qing.QING:
                self.qing.attach(provider)
                flags.append("--qing-cpu" if self.qing.device == "cpu" else "--qing")
            else:
                self.qing.stop()
            self.services.model(provider)
            if mic:
                self.services.speech()
            service = local.Session(provider, path, local_voice=audio and not azure)
            service.trace_path = path
            self.last_turn = latest_turn(path)[0]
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
            voice_name = self.qing.label if selected == qing.QING else selected
            memory = "生活摘录已开启" if provider.notes else "生活摘录未授权"
            return service, f"服务已启动 · {voice_name} · {memory}\n请保留本窗口。{tip}"

        self.background(launch, "正在启动本机 Agent 和 Windows 游戏…")

    def poll(self):
        while not self.progress.empty():
            self.status.set(self.progress.get_nowait())
        try:
            self.session, detail = self.queue.get_nowait()
            if isinstance(detail, list):
                issues = sum(not check.ok for check in detail)
                summary = f"预检完成，有 {issues} 项需检查" if issues else "预检通过，请在游戏内试说一句"
                lines = [("通过" if item.ok else "注意") + "　" + item.detail for item in detail]
                show = messagebox.showwarning if issues else messagebox.showinfo
                show(summary, "\n\n".join(lines) +
                     "\n\n首块合成耗时不含模型等待和游戏播放。开录前请按住 V 说话并核对实际声音。",
                     parent=self.root)
                detail = summary + "。预检不含麦克风采集或游戏内播放。"
            self.status.set(detail)
            self.launch_message = detail
            self.lock(False)
        except queue.Empty:
            if self.session and not self.session.thread.is_alive():
                self.session = None
                self.status.set("本机 Agent 已退出。")
                self.lock(False)
        self.ticks += 1
        if self.session and self.ticks % 15 == 0:
            turn, message = latest_turn(self.session.trace_path)
            if turn and turn != self.last_turn:
                self.last_turn = turn
                if message:
                    self.status.set(self.launch_message + "\n" + message)
        self.root.after(100, self.poll)

    def stop(self):
        if self.session:
            self.session.stop()
            self.session = None
        self.services.stop()
        self.qing.stop()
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
