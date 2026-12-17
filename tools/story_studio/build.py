"""Build a portable, offline writing desk using this checkout's actual defaults."""
import argparse
import base64
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = ROOT / "unity/Yining-Ever-With-You/Assets/Models/Characters/ShenYining/ShenYining.vrm"


def thumbnail():
    # Use the creator's embedded preview as-is. No avatar geometry or metadata.
    with MODEL.open("rb") as f:
        header = f.read(20)
        if header[:4] != b"glTF" or header[16:] != b"JSON":
            raise ValueError("Expected the project's GLB avatar")
        avatar = json.loads(f.read(int.from_bytes(header[12:16], "little")))
        idx = avatar["extensions"]["VRMC_vrm"]["meta"]["thumbnailImage"]
        image = avatar["images"][idx]
        view = avatar["bufferViews"][image["bufferView"]]
        if image["mimeType"] != "image/png" or view["buffer"] != 0:
            raise ValueError("Expected an embedded PNG")
        f.seek(8 + view.get("byteOffset", 0), 1)
        data = f.read(view["byteLength"])
        if not data.startswith(b"\x89PNG"):
            raise ValueError("Invalid preview")
        return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def render():
    from rehearse import simulate
    config = {name: json.loads((ROOT / "config" / f"{name}.json").read_text("utf-8"))
              for name in ("character", "scenario", "objects", "dates", "story", "psychology")}
    config["trials"] = simulate()
    if config["character"]["identity"]["id"] != "shen_yining" or config["scenario"]["id"] != "first_home_visit":
        raise ValueError("This notebook requires Shen Yining's first home visit")
    page = (HERE / "index.html").read_text("utf-8")
    for asset in ("studio.css", "writing.css", "window.svg", "chapters.js", "model.js", "brief.js", "sync.js",
                  "review.js", "dictation.js", "studio.js"):
        page = page.replace("{{" + asset + "}}", (HERE / asset).read_text("utf-8"))
    page = page.replace("{{portrait}}", thumbnail())
    page = page.replace("{{baseline}}", json.dumps(config, ensure_ascii=False).replace("<", r"\u003c"))
    return page


def build(output):
    page = render()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(page, encoding="utf-8")
    print(output.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / "runtime/以寧手记.html")
    build(parser.parse_args().output)
