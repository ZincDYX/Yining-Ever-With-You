"""The save owns the player identity, independently from erasable recollections."""

import pytest

from test_episodes import app, ask, command

BASE = dict(profile_id="case", session_id="session")
PLAYER = dict(display_name="小岚", gender="female")


def change(client, command_name, day, **values):
    return client.post("/v1/dates", json=dict(BASE, command=command_name, day=day, **values))


def current(client, profile="case"):
    return client.get("/v1/dates", params={"profile_id": profile}).json()


def test_identity_restart_clear_and_reset(tmp_path):
    db = tmp_path / "player.sqlite"
    with app(db, day=0) as (client, model):
        assert change(client, "start", 0, **PLAYER).status_code == 200
        ask(client, model, "窗边的风好舒服。")
        assert model.packet["player_profile"] == model.actor_input["player_profile"] == dict(
            PLAYER, address="小岚", address_style="name")
        assert current(client)["line"].startswith("小岚，")
        command(client, 1, "end")
    with app(db, day=0) as (client, _):
        assert current(client, "other")["gender"] == ""
        command(client, 1, "next")
        assert current(client)["display_name"] == "小岚"
        assert current(client)["day"] == 2
        assert change(client, "identify", 2, **PLAYER).status_code == 200
        assert change(client, "identify", 2, gender="male").status_code == 409
        body = dict(profile_id="case", confirm=True)
        assert client.post("/v1/memories/clear", json=body).status_code == 200
        assert current(client)["gender"] == "female"
        assert client.post("/v1/profiles/reset", json=body).status_code == 200
        assert current(client)["gender"] == current(client)["display_name"] == ""
        assert change(client, "start", 0, gender="nonbinary").status_code == 200


def test_legacy_save_can_identify_without_advancing():
    with app() as (client, _):
        assert current(client)["day"] == 1
        assert change(client, "identify", 1, gender="private").status_code == 200
        assert current(client)["phase"] == "playing"
        assert current(client)["day"] == 1
        assert change(client, "identify", 1, gender="private", display_name="A").status_code == 409


@pytest.mark.parametrize("name, gender", [("嵐", ""), ("海", "unknown"), ("a" * 17, "male"),
                                         ("<size=88>你好", "female"), ("--", "private")])
def test_bad_identity_is_not_committed(name, gender):
    with app(day=0) as (client, _):
        assert change(client, "start", 0, gender=gender, display_name=name).status_code == 422
        assert current(client)["day"] == 0


def test_chosen_address_is_not_generated_by_the_model(tmp_path):
    db = tmp_path / "repeat.sqlite"
    with app(db, day=0) as (client, model):
        assert change(client, "start", 0, gender="private", address_style="repeat").status_code == 422
        info = dict(display_name="田小兰", gender="private", address_style="repeat")
        assert change(client, "start", 0, **info).json()["line"].startswith("兰兰，")
        ask(client, model, "今天过得怎么样？")
        assert model.actor_input["player_profile"]["address"] == "兰兰"
    with app(db, day=0) as (client, _):
        assert current(client)["address"] == "兰兰"
        assert change(client, "identify", 1, gender="private", display_name="田小兰").status_code == 409
