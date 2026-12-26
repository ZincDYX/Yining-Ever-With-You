from test_episodes import app, ask, command, memories


def start(name):
    return dict(command="start", profile_id="case", session_id="session", day=0,
                display_name=name, gender="female", address_style="repeat")


def listing(client):
    return client.get("/v1/saves?profile_id=case").raise_for_status().json()


def select(client, key):
    return client.post("/v1/saves/open", json=dict(profile_id="case", id=key))


def test_switch_preserves_dates_identity_mind_and_history(tmp_path):
    original = tmp_path / "demo.sqlite3"
    with app(original, day=0) as (client, model):
        # The psychological projection decays with wall time even without a turn.
        store = client.app.state.core.store
        stamp = store.now()
        store.clock = lambda: stamp
        client.post("/v1/dates", json=start("江晓霜")).raise_for_status()
        ask(client, model, "其實我那次是故意失約的。", event="breach")
        command(client, 1, "end")
        command(client, 1, "next")
        previous = memories(client)
        assert previous
        mind = client.get("/v1/state/insight?profile_id=case").raise_for_status().json()
        created = client.post("/v1/saves/new", json=start("赵依秋")).raise_for_status().json()
        key = created["id"]
        assert created["date"]["day"] == 1 and created["date"]["address"] == "秋秋"
        assert client.get("/v1/saves/current?profile_id=case").json() == {"id": key, "turn": ""}
        # An old bridge can still finish a request. Its implicit slot never changes.
        assert memories(client) == previous
        client.headers["X-Yining-Save"] = key
        assert not memories(client)
        assert client.get("/v1/state/insight?profile_id=case").json() != mind
        assert listing(client)["current"] == key
        assert {row["label"] for row in listing(client)["items"]} == {"江晓霜", "赵依秋"}
        back = select(client, "original").raise_for_status().json()["date"]
        assert back["day"] == 2 and back["display_name"] == "江晓霜"
        assert not memories(client)
        client.headers["X-Yining-Save"] = "original"
        assert memories(client) == previous
        restored = client.get("/v1/state/insight?profile_id=case").json()
        assert restored == mind
    # Restart using a file chosen by the old launcher.
    with app(tmp_path / "saves" / (key + ".sqlite3"), day=0) as (client, _):
        client.app.state.core.store.clock = lambda: stamp
        assert listing(client)["current"] == key and not memories(client)
        assert select(client, "original").json()["date"]["day"] == 2
        client.headers["X-Yining-Save"] = "original"
        assert memories(client) == previous


def test_catalogue_is_scoped_and_bad_files_do_not_replace_old_games(tmp_path):
    with app(tmp_path / "demo.sqlite3", day=0) as (client, _):
        assert client.post("/v1/saves/new", json=start("<invalid>")).status_code == 422
        assert client.post("/v1/saves/new", json=dict(start("李"), day=1)).status_code == 422
        assert len(listing(client)["items"]) == 1
        ids = {client.post("/v1/saves/new", json=start("李")).json()["id"] for _ in range(2)}
        assert len(ids) == 2
        folder = tmp_path / "saves"
        broken = folder / "visit-20260630_010101_555555.sqlite3"
        broken.write_bytes(b"unreadable")
        (folder / "random.sqlite3").write_bytes(b"unrelated")
        rows = listing(client)["items"]
        assert len(rows) == 4 and not rows[-1]["available"]
        assert select(client, broken.stem).status_code == 409
        assert select(client, "../demo").status_code == 422
        assert select(client, "missing").status_code == 404
        assert client.get("/v1/dates?profile_id=case", headers={"X-Yining-Save": "missing"}).status_code == 404
        assert broken.read_bytes() == b"unreadable"
        assert select(client, "original").json()["date"]["day"] == 0


def test_in_memory_library():
    with app(day=0) as (client, _):
        client.post("/v1/saves/new", json=start("北辰")).raise_for_status()
        assert len(listing(client)["items"]) == 2


def test_standard_launcher_files_and_named_visit_are_one_library(tmp_path):
    runtime = tmp_path / "runtime"
    with app(runtime / "local.sqlite3", day=1):
        pass
    with app(runtime / "chat.sqlite3", day=0) as (client, _):
        result = client.post("/v1/saves/new", json=start("禾青")).raise_for_status().json()
        key = result["id"]
        assert {item["id"] for item in listing(client)["items"]} == {"legacy", "original", key}
    with app(runtime / "player-saves" / (key + ".sqlite3"), day=0) as (client, _):
        assert listing(client)["current"] == key
        assert select(client, "legacy").json()["date"]["day"] == 1
        assert select(client, "original").json()["date"]["day"] == 0
        assert select(client, key).json()["date"]["display_name"] == "禾青"
