import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
import pytest
from yining_agent.providers import MockProvider
from fastapi.testclient import TestClient

from yining_agent import api
from yining_agent.contracts import ROOT

sys.path.insert(0, str(ROOT / "tools/story_studio"))
import serve
from rehearse import simulate


def test_story_editions_are_atomic_and_reload_without_restart(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    target = tmp_path / "config/story.json"
    first = {"format":"yining.canon.v1", "revision":0, "finals":{}}
    target.write_text(json.dumps(first), encoding="utf8")
    monkeypatch.setattr(api, "ROOT", tmp_path)
    monkeypatch.setattr(serve, "TARGET", target)
    with serve.StudioServer(("127.0.0.1", 0), serve.Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            assert serve.can_reopen(server.server_port)
            with TestClient(api.create_app(tmp_path / "isolated.db", provider=MockProvider())) as agent, httpx.Client(
                    base_url=url, trust_env=False) as editor:
                assert agent.get("/health").json()["story_revision"] == 0
                second = dict(first, revision=1, finals={"firstLine":"我把我的畫室借你一天。"})
                payload = {"previous":first, "candidate":second}
                headers = {"Origin":url, "X-Yining-Editor":"1"}
                assert editor.post("/save", json=payload).status_code == 403
                bad = dict(headers, Origin="https://example.invalid")
                assert editor.post("/save", headers=bad, json=payload).status_code == 403
                assert editor.post("/save", headers=headers, json=payload).status_code == 200
                assert agent.get("/health").json()["story_revision"] == 1
                date = agent.post("/v1/dates", json=dict(profile_id="p",session_id="s",command="start",day=0))
                assert date.json()["line"] == second["finals"]["firstLine"]
                assert editor.post("/save", headers=headers, json=payload).status_code == 409
                secret = dict(first, revision=2, finals={"secret":"no"})
                assert editor.post("/save", headers=headers, json={"previous":second,"candidate":secret}).status_code == 422
                assert json.loads(target.read_bytes()) == second
        finally:
            server.shutdown()
            thread.join()


def test_scenarios_cover_all_six_endings():
    cases = simulate()
    assert len({c["ending"] for c in cases.values()}) == 6
    assert cases["repeat"]["after"]["mood"] < cases["repeat"]["before"]["mood"]
    assert cases["friend"]["before"] == cases["friend"]["after"]
    assert cases["end"]["next"] is None


@pytest.fixture
def git_workspace():
    # Keep .git/objects paths below the Windows limit even with sandboxed TEMP.
    (ROOT / "runtime").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / "runtime", ignore_cleanup_errors=True) as path:
        yield Path(path)


def test_reviewed_push_and_intermediate_draft_protection(git_workspace, monkeypatch):
    """Run real commit and push operations against an isolated local Git remote."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import sync_story as sync

    remote = git_workspace / "remote.git"
    checkout = git_workspace / "test"
    checkout.mkdir()
    monkeypatch.setattr(sync, "ROOT", checkout)
    monkeypatch.setattr(sync, "ORIGIN", remote.as_posix())
    monkeypatch.setattr(sync, "scan", lambda **kwargs: 0)
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv("GIT_" + role + "_NAME", "Writer")
        monkeypatch.setenv("GIT_" + role + "_EMAIL", "writer" + "@users.noreply.github.com")
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)
    git = sync.git
    git("init", "--bare", remote.as_posix())
    git("init", "-b", "feat/story-test")
    git("config", "commit.gpgsign", "false")
    git("remote", "add", "origin", sync.ORIGIN)
    path = checkout / sync.PATH
    path.parent.mkdir()
    initial = {"format":"yining.canon.v1", "revision":0, "finals":{}}
    path.write_text(json.dumps(initial), encoding="utf8")
    git("add", sync.PATH)
    git("commit", "-m", "init")
    git("push", "origin", "HEAD")
    start = git("rev-parse", "HEAD")
    publication = dict(initial, revision=1, finals={"firstLine":"你來了。"})
    path.write_text(json.dumps(publication, ensure_ascii=False), encoding="utf8")
    (checkout / "private.txt").write_text("draft", encoding="utf8")
    monkeypatch.setattr("builtins.input", lambda _: "cancel")
    sync.main()
    assert git("rev-parse", "HEAD") == start
    monkeypatch.setattr("builtins.input", lambda _: "PUSH")
    sync.main()
    sync.main()
    assert git("ls-remote", "origin", "refs/heads/feat/story-test").split()[0] == git("rev-parse", "HEAD")
    assert git("ls-tree", "-r", "--name-only", "HEAD") == sync.PATH
    assert json.loads(git("show", "HEAD:" + sync.PATH)) == publication
    path.write_text(json.dumps(initial), encoding="utf8")
    git("commit", "-m", sync.MESSAGE, "--", sync.PATH)
    path.write_text(json.dumps(publication), encoding="utf8")
    with pytest.raises(SystemExit, match="未推送"):
        sync.main()
    with pytest.raises(SystemExit, match="main"):
        sync.check_target("main")
