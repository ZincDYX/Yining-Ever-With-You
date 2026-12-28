"""Launcher checks. Build a new report from measurements, never redact a raw log."""
import asyncio
import json
import platform
import re
import subprocess
from datetime import datetime
from time import monotonic
from types import SimpleNamespace
from urllib.parse import urlsplit

import model_session as local
import qing_voice as qing
import recording_check as checks
from diagnostic_trace import error_kind, recent, summarize
from yining_agent.dialogue import error_code
from yining_agent.episode_flow import turn_budget


def configuration(provider):
    if provider is None:
        return {"valid": False}
    official = urlsplit(provider.url).hostname == "api.deepseek.com"
    return dict(
        valid=True, endpoint="local" if provider.loopback else "deepseek" if official else "compatible",
        output=provider.output if provider.output in ("live", "text", "json_object", "json_schema") else "unknown",
        flow="episodes" if provider.episodes else "classic",
        effort=provider.effort if provider.effort in ("disabled", "none") else "provider_default",
        model_family="deepseek" if "deepseek" in provider.model.lower() else "other",
        legacy_limit=provider.limit_field == "max_tokens", notes=bool(provider.notes),
        budget_ms=round(1000 * (turn_budget(provider) if provider.episodes else provider.budget)))


def _report(runtime):
    revision = "unknown"
    if (local.ROOT / ".git").exists():
        try:
            output = subprocess.check_output(["git", "rev-parse", "--short=10", "HEAD"], cwd=local.ROOT,
                                             stderr=subprocess.DEVNULL, timeout=2,
                                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if re.fullmatch(rb"[0-9a-f]{10,40}", output.strip()):
                revision = output.strip().decode("ascii")
        except (OSError, subprocess.SubprocessError):
            pass
    return {"schema": "yining.diagnostics.v1", "python": platform.python_version(), "checkout": revision,
            "units": "ms", "order": "newest_first", **recent(runtime)}


def _guidance(report):
    cfg = report.get("configuration")
    if cfg and not cfg["valid"]:
        yield "连接配置无效，核对模型 ID 和接口格式。"
    if cfg and cfg.get("flow") == "classic":
        yield "当前使用兼容流程。服务支持时选流式对话 SSE，重启服务后复测。"
    if cfg and cfg.get("effort") == "provider_default" and cfg.get("output") == "live":
        yield "推理参数由服务商决定，请核对是否开启深度思考。"
    checks_run = report.get("checks", {})
    if checks_run.get("agent", {}).get("status") == "需检查":
        yield "本机 8765 端口不可用，请确认旧启动器是否仍在运行。"
    if checks_run.get("client", {}).get("status") == "需检查":
        yield "游戏包缺失或可能过旧，请在「安装与高级设置」中构建或更新。"
    if checks_run.get("asr", {}).get("status") in ("需检查", "未通过"):
        yield "请在「安装与高级设置」中重新安装中文识别。"
    if checks_run.get("voice", {}).get("device") == "cpu":
        yield "晴使用 CPU 整句合成，字幕到声音可能等待较久。"
    turns = report["recent"] + ([report["probe"]] if "probe" in report else [])
    if any(r["error"] in ("http_401", "http_403") for r in turns):
        yield "鉴权失败或无调用权限，请在本机核对密钥及模型授权。"
    if any(r["error"] in ("http_400", "http_404", "http_422") for r in turns):
        yield "请核对接口、模型 ID、推理参数和输出格式是否兼容。"
    if any(row.get("flow") == "classic" for row in report["recent"]):
        yield "最近有兼容模式回合，请核对运行时配置。"
    calls = [stage for row in turns for stage in row.get("model_calls", {}).values()]
    if any(c.get("rate_limited") for c in calls) or any(r["error"] == "http_429" for r in turns):
        yield "服务返回 429，请检查配额及并发限制。"
    if any(r["error"] == "timeout" or any(k.endswith("_timeout_retry") for k in r["flags"]) for r in turns):
        yield "有模型请求超时，请对照各阶段的首段内容和重试计时。"
    if any(r["timings"].get("repairs") or "invalid_judgment" in r["flags"] for r in turns):
        yield "出现重新拟稿或核验格式错误，可对照对应阶段的请求次数。"
    if any(c.get("playback_ms", 0) > c.get("subtitle_ms", 0) + 2000
           for row in turns if "subtitle_ms" in (c := row.get("unity", {}))):
        yield "部分回合字幕出现后超过两秒才启动播放，请排查语音服务。"
    if report["unreadable_saves"]:
        yield "部分存档暂时无法读取，关闭游戏后可重试。"


def _recent_summary(rows):
    if not rows:
        return "当前没有可用的玩家回合。"
    def wait(row):
        client = row.get("unity", {})
        return max(client.get("subtitle_ms", 0), row["timings"].get("elapsed_ms", 0))

    slowest = max(rows, key=wait)
    client = slowest.get("unity", {})
    terms = [("Agent", slowest["timings"].get("elapsed_ms")),
             ("字幕", client.get("subtitle_ms")), ("播放", client.get("playback_ms"))]
    summary = " · ".join(f"{name} {value / 1000:.2f} 秒" for name, value in terms if value is not None)
    return ("等待最久一轮 · " + summary) if summary else "旧记录缺少计时。"


def _save(runtime, report):
    folder = runtime / "diagnostics"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("Yining-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    report["guidance"] = list(_guidance(report))
    with path.open("x", encoding="utf8") as file:
        json.dump(report, file, ensure_ascii=False, allow_nan=False, indent=2)
    lines = [f"已导出最近 {len(report['recent'])} 轮的脱敏计时。", _recent_summary(report["recent"])]
    for key, label in (("client", "桌面包"), ("agent", "服务端口"), ("devices", "设备"),
                       ("model", "模型"), ("asr", "语音识别"), ("voice", "语音播放")):
        result = report.get("checks", {}).get(key)
        if result:
            lines.append(f"{label} · {result['status']} · {result['wall_ms'] / 1000:.2f} 秒")
    lines.extend(report["guidance"])
    lines.append(f"只需分享以下 JSON 文件，报告未上传。\nruntime/diagnostics/{path.name}")
    return "\n".join(lines)


def export_recent():
    runtime = local.ROOT / "runtime"
    return _save(runtime, _report(runtime))


def run(services, provider, voice, selected, mic, progress):
    runtime = local.ROOT / "runtime"
    report = _report(runtime)
    report["configuration"] = configuration(provider)
    results = report["checks"] = {}

    def measure(name, title, operation, skip=""):
        progress("正在诊断" + title + "…")
        metrics = results[name] = {}
        start = monotonic()
        try:
            if skip:
                metrics["status"] = skip
            else:
                passed, _ = operation(metrics)
                metrics["status"] = "通过" if passed else "需检查"
        except Exception as exc:
            metrics.update(status="未通过", error=error_kind(error_code(exc)))
        finally:
            metrics["wall_ms"] = round(1000 * (monotonic() - start))

    def probe(metrics):
        services.model(provider)
        status = asyncio.run(local.probe(provider, on_trace=lambda t: report.update(probe=summarize(t))))
        metrics["recall_passed"] = bool(status[0])
        return status

    scripts = local.ROOT / "unity/Yining-Ever-With-You/Assets/Scripts"
    measure("client", "桌面包", lambda _: checks.client(local.PLAYER, scripts))
    measure("agent", "服务端口", lambda _: checks.agent_port())
    measure("devices", "设备", lambda _: checks.devices(mic, selected != qing.SILENT))
    measure("model", "模型和记忆", probe, "配置无效，未请求" if provider is None else "")
    measure("asr", "语音识别", lambda row: checks.recognition(services, mic, metrics=row),
            "" if mic else "未启用")
    skip = {qing.SILENT: "未启用", qing.AZURE: "外部语音未测"}.get(selected, "")
    if selected == qing.QING and not qing.installed():
        skip = "未安装晴"
    measure("voice", "语音播放",
            lambda row: checks.output(selected, voice, provider or SimpleNamespace(), metrics=row), skip)
    results["voice"]["preset"] = {qing.QING: "qing", qing.STANDARD: "standard",
                                   qing.SILENT: "silent", qing.AZURE: "azure"}.get(selected, "unknown")
    return _save(runtime, report)
