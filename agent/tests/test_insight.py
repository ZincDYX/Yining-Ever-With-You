"""A journal view must neither change the relationship nor invent activity."""

from test_episodes import app, ask


def view(client):
    r = client.get("/v1/state/insight", params={"profile_id": "case"})
    r.raise_for_status()
    obj = r.json()
    return obj, {a["key"]: a for a in obj["gauges"]}


def test_view_reports_committed_changes_across_restart(tmp_path):
    path = tmp_path / "insight.sqlite"
    with app(path) as (c, model):
        start, before = view(c)
        assert all(row["delta"] == 0 for row in before.values())
        ask(c, model, "对不起，那天我明知道有约还故意没去。", event="breach")
        after, rows = view(c)
        assert rows["trust"]["value"] < before["trust"]["value"]
        assert rows["trust"]["delta"] < 0
        assert after["events"] > start["events"]
        assert after["attitude"] and "对不起" not in str(after)
        assert len(rows) == 12
    with app(path, day=0) as (c, _):
        restored, again = view(c)
        assert restored["events"] == after["events"]
        assert again["trust"] == rows["trust"]
        assert c.post("/v1/memories/clear", json=dict(profile_id="case", confirm=True)).is_success
        assert view(c)[1]["trust"] == before["trust"]


def test_no_memory_does_not_expose_profile_history():
    with app(mode="NoMemory") as (c, _):
        assert view(c)[0]["events"] == 0
