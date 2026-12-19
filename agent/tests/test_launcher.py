"""Verify launcher compatibility on an isolated port, without running Unity or a model."""

import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from yining_agent.api import create_app
from yining_agent.contracts import ROOT
from yining_agent.providers import MockProvider


@pytest.mark.parametrize("option", ["0", "1"])
def test_health_advertises_speech_setting(tmp_path, monkeypatch, option):
    monkeypatch.setenv("YINING_LOCAL_VOICE", option)
    with TestClient(create_app(tmp_path / "save.db", provider=MockProvider())) as client:
        health = client.get("/health").json()
        assert health["local_voice_enabled"] is (os.name == "nt" and option == "1")
        assert health["provider"] == "mock:rules-v1"
        if not health["local_voice_enabled"]:
            response = client.post("/v1/speech", json={"text": "早安", "locale": "zh-CN"})
            assert response.status_code == 503 and response.json()["detail"] == "speech_disabled"


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_auto_launch_checks_real_health_before_player(tmp_path, monkeypatch, shell):
    exe = shutil.which(shell)
    if not exe:
        pytest.skip("Windows PowerShell unavailable")
    monkeypatch.setenv("YINING_LOCAL_VOICE", "0")
    with TestClient(create_app(tmp_path / "test.db", provider=MockProvider())) as client:
        health = client.get("/health").json()

    health["provider"] = "chat:fixture"
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(health).encode())

        def log_message(self, *args):
            pass

    # Import only the three preflight functions via the PowerShell parser.
    # All requests use an ephemeral loopback port. Start-Process is never called.
    program = r"""
    $ErrorActionPreference='Stop'
    $tree=[System.Management.Automation.Language.Parser]::ParseFile(
        $env:TEST_PLAY_SCRIPT, [ref]$null, [ref]$null)
    $functions=$tree.FindAll({param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
    }, $false)
    foreach ($function in $functions) {
        . ([scriptblock]::Create($function.Extent.Text))
    }
    function Expect-Rejection([scriptblock]$Operation) {
        try { & $Operation }
        catch { return }
        throw 'Unsafe reuse was accepted'
    }
    Assert-YiningAutoMode
    $info=Get-YiningAgentHealth
    Assert-YiningAgentHealth $info $false
    Expect-Rejection { Assert-YiningAgentHealth $info $true }
    $info.local_voice_enabled=$true
    Assert-YiningAgentHealth $info $true
    Expect-Rejection { Assert-YiningAgentHealth $info $false }
    $info.local_voice_enabled='false'
    Expect-Rejection { Assert-YiningAgentHealth $info $false }
    $info.PSObject.Properties.Remove('local_voice_enabled')
    Expect-Rejection { Assert-YiningAgentHealth $info $false }
    $info=Get-YiningAgentHealth
    $info.provider='mock:rules-v1'
    Expect-Rejection { Assert-YiningAgentHealth $info $false }
    $info.provider='chat:fixture'
    $info.mode='NoMemory'
    Expect-Rejection { Assert-YiningAgentHealth $info $false }
    $env:YINING_PROVIDER='mock'
    Expect-Rejection { Assert-YiningAutoMode }
    Write-Output 'verified'
    """
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            script = tmp_path / "play.ps1"
            original = (ROOT / "scripts/play.ps1").read_text(encoding="utf-8")
            script.write_text(original.replace("8765", str(server.server_port)), encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("YINING_")}
            env.update(TEST_PLAY_SCRIPT=str(script), YINING_PROVIDER="chat")
            result = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", program],
                                    capture_output=True, timeout=40, env=env)
            assert result.returncode == 0 and b"verified" in result.stdout, result.stderr
            assert hits == ["/health", "/health"]
        finally:
            server.shutdown()
            thread.join(timeout=5)
