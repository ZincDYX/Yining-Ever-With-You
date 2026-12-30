"""Local Windows launcher. Never puts model credentials in the browser or Unity."""
import asyncio
import json
import os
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
import launcher_setup as setup
import qing_voice as qing
import recording_check

PAPER = "#fcf9f4"
INK = "#312937"
WINE = "#893c52"
MUTED = "#735f65"
GREEN = "#236459"
FONT = "Microsoft YaHei UI"
OUTPUT = {"流式对话 SSE": "live", "JSON 对象": "json_object", "严格 JSON Schema": "json_schema", "纯文本 JSON": "text"}
DISPLAY = {"桌面": "", "PCVR": "--xr", "模拟射线": "--xr-sim"}


def configure_runtime(argv):
    """A process-local opt-in. Do not select a service, credentials or consent for the user."""
    if "--grounded" in argv or "--continuity" in argv:
        os.environ.update(YINING_AGENT_RUNTIME="continuity" if "--continuity" in argv else "grounded",
                          YINING_LIVE_FORMAT="json_schema",
                          YINING_STREAM_REVIEWS="1")


def grounded_mode():
    return (os.getenv("YINING_AGENT_RUNTIME") in ("grounded", "continuity")
            and os.getenv("YINING_LIVE_FORMAT") == "json_schema")


def game_flags(display, mic, voice, argv):
    mode = DISPLAY[display]
    flags = [mode] if mode else []
    if mode == "--xr":
        flags.extend(arg for arg in argv if arg in ("--stick-travel", "--room-scale-only"))
    flags.append("--whisper" if mic else "--no-mic")
    flags.append({qing.SILENT: "--subtitles", qing.AZURE: "--azure-voice"}.get(voice, "--local-voice"))
    return flags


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
        self.voice = tk.StringVar(value=qing.AZURE if self.azure else qing.QING)
        self.display = tk.StringVar(value=next((name for name, flag in DISPLAY.items()
                                               if flag and flag in sys.argv), "桌面"))
        self.busy = False
        root.title("沈以宁  ·  Ever With You")
        root.configure(bg=PAPER)
        root.resizable(True, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.option_add("*Font", (FONT, 10))
        root.option_add("*TCombobox*Listbox.font", (FONT, 10))
        outer = tk.Frame(root, bg=PAPER)
        outer.pack(padx=18, pady=10, fill="both", expand=True)
        self.base = tk.StringVar(value="https://api.deepseek.com/v1")
        self.model = tk.StringVar()
        self.key = tk.StringVar()
        self.output = tk.StringVar(value=next(iter(OUTPUT)))
        self.save = tk.BooleanVar()
        self.notes = tk.BooleanVar()
        self.old = tk.BooleanVar()
        self.legacy = tk.BooleanVar()
        self.effort = tk.StringVar(value="")
        self.fields = []
        self.status = tk.StringVar(value="填写自己的模型 ID 和密钥，使用其他兼容服务请先改地址。"
                                   "启动时会提示补齐缺少的组件，录制前建议先做一键诊断。")
        self.readiness = tk.StringVar()
        header = tk.Frame(outer, bg=PAPER)
        header.pack(fill="x", pady=(0, 7))
        tk.Label(header, bg=PAPER, fg=WINE, text="沈以宁   /   Ever With You",
                 font=(FONT, 12, "bold")).pack(side="left")
        tk.Label(header, bg=PAPER, fg=GREEN, textvariable=self.readiness,
                 font=(FONT, 9)).pack(side="right")

        tabs = ttk.Notebook(outer)
        tabs.pack(fill="both", expand=True)
        self._game_tab(tabs)
        self._settings_tab(tabs)
        self._actions(outer)
        if restore:
            self._restore()
        self.lock(False)
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
        root.after(100, self.poll)

    def _game_tab(self, tabs):
        self.form = tk.Frame(tabs, bg=PAPER, padx=12, pady=7)
        tabs.add(self.form, text="  开始游戏  ")
        runtime = "连续性验证" if os.getenv("YINING_AGENT_RUNTIME") == "continuity" else "证据核验"
        self.label(f"对话模型    ·    {runtime}模式（需要流式和严格结构化输出）" if grounded_mode()
                   else "对话模型    ·    OpenAI 兼容接口", 10, INK, True)
        self.entry("Base URL", self.base)
        self.entry("模型 ID", self.model)
        self.entry("API Key", self.key, secret=True)
        self.base.trace_add("write", self.endpoint_changed)
        row = self.row()
        self.caption(row, "对话模式")
        self.choice(row, self.output, list(OUTPUT), 18)
        self.checkbox(row, "本机加密保存连接和密钥", self.save).pack(side="right")
        self.line()
        voices = self.row()
        self.caption(voices, "女友声线")
        choices = [qing.QING, qing.STANDARD, qing.SILENT]
        if self.azure:
            choices.append(qing.AZURE)
        self.choice(voices, self.voice, choices, 18)
        audition = self.button(voices, "试听晴" if qing.installed() else "安装并试听晴",
                               self.audition, quiet=True)
        audition.pack(side="right")
        self.fields.append(audition)
        self.audition_btn = audition
        row = self.row()
        self.caption(row, "游玩方式")
        self.choice(row, self.display, list(DISPLAY), 18)
        self.checkbox(row, "按住 V 或右握把说话", self.mic).pack(side="right")
        self.checkbox(self.form, "记住人物、物品、计划、摘录和推测，允许暂存原话并发给所选模型补核", self.notes).pack(anchor="w")
        self.label("原话在本机暂存，补核可能再次发送。核验后删除，超过 24 小时在下次访问时清理。", 9, MUTED)
        self.label("不勾选仍会保留标准偏好、关系事件和已确认的场景经历。", 9, MUTED)

    def _settings_tab(self, tabs):
        self.form = tk.Frame(tabs, bg=PAPER, padx=12, pady=7)
        tabs.add(self.form, text="  安装与高级设置  ")
        self.label("本机准备    ·    首次启动也会按所选设置提示安装", 10, INK, True)
        row = self.row()
        for text, task in (("构建 / 更新游戏", setup.BUILD), ("安装中文识别", setup.ASR),
                           ("安装原声晴", setup.VOICE)):
            action = self.button(row, text, lambda choice=task: self.install(choice))
            action.pack(side="left", padx=(0, 6))
            self.fields.append(action)
        self.label("构建需要 Unity 6000.7.0f1。晴在本机合成，自动选择单卡流式或较慢的 CPU。", 9, MUTED)
        self.line()
        self.label("模型兼容性与存档", 10, INK, True)
        row = self.row()
        self.caption(row, "流式推理参数")
        self.choice(row, self.effort, ("", "none", "disabled"), 11)
        self.checkbox(row, "旧版 max_tokens", self.legacy).pack(side="right")
        self.label("推荐流式对话 SSE。推理参数留空时，直连 DeepSeek 官方接口自动关闭深度思考。\n其他服务沿用其默认值，仅在服务明确支持时更改。", 9, MUTED)
        self.checkbox(self.form, "沿用旧桌面版存档（默认使用独立的模型存档）", self.old).pack(anchor="w")
        self.clear_btn = self.button(self.form, "清除本机连接资料", self.clear, quiet=True)
        self.clear_btn.pack(anchor="w")

    def _actions(self, outer):
        self.form = outer
        area = tk.Label(outer, bg="#f1e8e5", fg=INK, textvariable=self.status,
                        anchor="w", justify="left", padx=13, pady=5, height=3, width=58,
                        wraplength=500, font=(FONT, 10))
        area.pack(fill="x", pady=(8, 3))
        area.bind("<Configure>", lambda event: area.configure(wraplength=max(100, event.width - 30)))
        buttons = self.row()
        self.test_btn = self.button(buttons, "测试连接", self.test, quiet=True)
        self.test_btn.pack(side="left")
        check = self.button(buttons, "录制预检", self.preflight, quiet=True)
        check.pack(side="left", padx=(5, 0))
        self.fields.append(check)
        self.export_btn = self.button(buttons, "导出最近耗时", self.export, quiet=True)
        self.export_btn.pack(side="left", padx=5)
        self.stop_btn = self.button(buttons, "停止服务", self.stop, quiet=True)
        self.stop_btn.pack(side="left")
        self.start_btn = self.button(buttons, "启动游戏", self.start, primary=True)
        self.start_btn.pack(side="right")
        diagnostic = self.button(buttons, "一键诊断", self.diagnose)
        diagnostic.pack(side="right", padx=6)
        self.fields.append(diagnostic)

    def _restore(self):
        try:
            saved = local.PROFILE.exists()
            cfg = local.load() if saved else local_services.defaults()
            if not cfg:
                return
            self.base.set(cfg["url"])
            self.model.set(cfg["model"])
            self.output.set(next(k for k, v in OUTPUT.items() if v == cfg["output"]))
            self.legacy.set(cfg["legacy_limit"])
            self.effort.set(cfg.get("effort", ""))
            self.key.set(cfg["key"])
            self.save.set(saved)
            if self.model.get():
                self.status.set("已加载本机配置。" + ("录制前建议先做一键诊断。" if cfg["output"] == "live"
                                else "保留了旧版兼容模式，可能较慢。接口支持时建议改用「流式对话 SSE」。"))
        except (OSError, KeyError, StopIteration, ValueError, TypeError):
            self.status.set("无法读取旧连接资料，请重新输入。")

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

    def choice(self, row, variable, values, width):
        menu = ttk.Combobox(row, textvariable=variable, values=values, width=width,
                            state="readonly", font=(FONT, 10))
        menu.pack(side="left", ipady=2)
        self.fields.append(menu)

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
        self.export_btn.configure(state="disabled" if busy else "normal")
        self.audition_btn.configure(text="试听晴" if qing.installed() else "安装并试听晴")
        if not busy:
            self.readiness.set(setup.status())

    def clear(self):
        try:
            local.PROFILE.unlink(missing_ok=True)
            self.key.set("")
            self.save.set(False)
            self.status.set("已移除本机保存的连接文件并清空密钥，游戏存档保留。")
        except OSError:
            self.status.set("无法删除本机连接文件，请检查文件权限。")

    def configure(self, *, persist=True):
        cfg = dict(url=self.base.get().strip(), model=self.model.get().strip(), key=self.key.get().strip(),
                   output=OUTPUT[self.output.get()], legacy_limit=self.legacy.get(), effort=self.effort.get())
        if grounded_mode() and cfg["output"] != "live":
            self.status.set("证据核验模式需要选「流式对话 SSE」。如接口不支持，请用普通启动模式。")
            return None
        try:
            provider = local.ChatProvider(**cfg, notes=self.notes.get())
        except ValueError:
            self.status.set("请检查地址、模型 ID 和密钥。远端只允许 HTTPS，本机可用 HTTP。")
            return
        if not cfg["key"] and urlsplit(provider.url).hostname not in ("localhost", "127.0.0.1", "::1"):
            self.status.set("请输入 API Key。使用本机模型可以留空。")
            return
        if not persist:
            return provider
        try:
            if self.save.get():
                local.save(cfg)
            elif local.PROFILE.exists():
                local.PROFILE.unlink()
        except OSError:
            self.status.set("无法更新加密连接资料。请检查 Windows 账户和文件权限。")
            return
        return provider

    def background(self, job, message, report_title=None):
        active = self.session
        self.lock(True)
        self.status.set(message)

        def run():
            try:
                session, detail = job()
            except local_services.ServiceError as exc:
                self.queue.put((active, str(exc), None))
            except Exception:
                self.queue.put((active, "操作失败。请核对本机安装和配置，未记录任何密钥。", None))
            else:
                self.queue.put((session, detail, report_title))

        threading.Thread(target=run, daemon=True).start()

    def test(self):
        if not messagebox.askokcancel("测试连接", "将使用虚构偏好测试一次记忆，可能多次调用对话模型并计费。", parent=self.root):
            return
        provider = self.configure()
        if provider:
            def check():
                self.services.model(provider)
                ok, detail = asyncio.run(local.probe(provider))
                return None, ("通过 · " if ok else "未通过 · ") + detail
            self.background(check, "正在使用虚构偏好测试一轮对话，模型可能计费…")

    def diagnose(self):
        import diagnostics
        provider = self.configure(persist=False)
        notice = "读取最近 5 轮的耗时和错误分类，不导出对话和存档内容。报告仅保存在本机。"
        notice += ("\n使用虚构对话测试模型，可能多次调用并计费。"
                   if provider else "\n模型配置不完整，跳过付费模型请求，继续生成诊断报告。")
        notice += "\n识别使用合成样音，不打开麦克风。将试听已安装的本机语音，CPU 模式可能需要几分钟。"
        if not messagebox.askokcancel("一键诊断", notice, parent=self.root):
            return
        selected, mic = self.voice.get(), self.mic.get()

        def run():
            return None, diagnostics.run(self.services, provider, self.qing, selected, mic, self.progress.put)

        self.background(run, "正在生成本机脱敏诊断…", "一键诊断")

    def export(self):
        import diagnostics
        if not messagebox.askokcancel("导出最近耗时", "读取最近 5 轮的耗时和错误分类，不导出对话和存档内容。"
                                   "\n仅在本机生成文件，不调用模型或上传数据。", parent=self.root):
            return
        active = self.session
        self.background(lambda: (active, diagnostics.export_recent()), "正在导出最近耗时…", "最近耗时")

    def install(self, task):
        if not messagebox.askokcancel("本机准备", setup.describe([task]), parent=self.root):
            return

        def run():
            if task == setup.ASR:
                self.services.stop(8766)
            if task == setup.VOICE:
                self.qing.stop()
            setup.prepare([task], self.progress.put)
            return None, task + "完成。"

        self.background(run, "正在准备…")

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
        install = not qing.installed()
        if install and not messagebox.askokcancel(
                "安装「以寧 · 晴」", setup.HELP[setup.VOICE] + "\n试听不使用对话模型或密钥。", parent=self.root):
            return
        self.voice.set(qing.QING)

        def listen():
            if install:
                qing.install(self.progress.put)
            try:
                self.qing.audition()
            except local_services.ServiceError:
                raise
            except (OSError, ValueError, RuntimeError):
                return None, "「晴」试听未完成，请检查设备、内存和安装。未切换至其他音色。"
            return None, f"{self.qing.label} · 已试听日常和冷声，启动游戏会沿用这条声线。"

        self.background(listen, "正在下载并安装「晴」，完成后自动试听…" if install else
                        "正在本机合成日常和冷声，CPU 模式可能需要几分钟…")

    def start(self):
        selected = self.voice.get()
        port = recording_check.agent_port()
        if not port.ok:
            self.status.set(port.detail)
            return
        provider = self.configure()
        if not provider:
            return
        path = local.ROOT / ("runtime/local.sqlite3" if self.old.get() else "runtime/chat.sqlite3")
        host = urlsplit(provider.url).hostname
        tasks = setup.missing(selected, self.mic.get())
        if setup.BUILD not in tasks and not setup.build_status().ok:
            rebuild = messagebox.askyesnocancel(
                "游戏可能需要更新", "发现比客户端更新的脚本。选择「是」重新构建，「否」仍使用已有客户端。"
                "\n" + setup.HELP[setup.BUILD], parent=self.root)
            if rebuild is None:
                return
            if rebuild:
                tasks.insert(0, setup.BUILD)
        notice = setup.describe(tasks) + "\n\n" if tasks else ""
        if not messagebox.askokcancel("开始约会", notice + f"将使用 {host} 的模型与 {path.name} 存档。"
                                      "\n游戏会发送对话、相关记忆、角色资料和场景状态。\n约会中停顿时也会主动调用模型，可能计费。允许继续？", parent=self.root):
            return

        mic, audio = self.mic.get(), selected != qing.SILENT
        azure = selected == qing.AZURE
        flags = game_flags(self.display.get(), mic, selected, sys.argv)

        def launch():
            setup.prepare(tasks, self.progress.put)
            if selected == qing.QING:
                self.progress.put("正在加载原声晴，自动选择单卡流式或 CPU 整句合成…")
                self.qing.attach(provider)
                flags.append("--qing-cpu" if self.qing.device == "cpu" else "--qing")
            else:
                self.qing.stop()
            self.services.model(provider)
            if mic:
                self.progress.put("正在准备本机语音识别…")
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
            if mic and "--xr" in flags:
                tip = "按住右握把说话，松开校对后用右扳机发送。"
            voice_name = self.qing.label if selected == qing.QING else selected
            memory = "生活摘录已开启" if provider.notes else "生活摘录未授权"
            return service, f"服务已启动 · {voice_name} · {memory}\n请保留本窗口。{tip}"

        self.background(launch, "正在启动本机 Agent 和 Windows 游戏…")

    def poll(self):
        while not self.progress.empty():
            self.status.set(self.progress.get_nowait())
        try:
            self.session, detail, report_title = self.queue.get_nowait()
            if report_title:
                if messagebox.askyesno(report_title, detail + "\n\n打开报告所在的文件夹？", parent=self.root):
                    try:
                        os.startfile(local.ROOT / "runtime/diagnostics")
                    except OSError:
                        messagebox.showwarning("无法打开文件夹", "请在项目下查看 runtime/diagnostics。", parent=self.root)
                detail = detail.splitlines()[0] + "\n报告保存在项目下的 runtime/diagnostics 文件夹。"
            elif isinstance(detail, list):
                issues = sum(not check.ok for check in detail)
                summary = f"预检完成，有 {issues} 项需检查" if issues else "预检通过，请在游戏内试说一句"
                lines = [("通过" if item.ok else "注意") + "　" + item.detail for item in detail]
                show = messagebox.showwarning if issues else messagebox.showinfo
                show(summary, "\n\n".join(lines) +
                     "\n\n首块合成耗时不含模型等待和游戏播放。开录前请按住 V 说话并核对实际声音。",
                     parent=self.root)
                detail = summary + "。预检不含麦克风采集或游戏内播放。"
            elif self.session:
                self.launch_message = detail
            self.status.set(detail)
            self.lock(False)
        except queue.Empty:
            if self.session and not self.session.thread.is_alive():
                self.session = None
                self.status.set("本机 Agent 已退出。")
                self.lock(False)
        self.ticks += 1
        if self.session and not self.busy and self.ticks % 15 == 0:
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
    configure_runtime(sys.argv[1:])
    root = tk.Tk()
    Window(root)
    root.mainloop()
