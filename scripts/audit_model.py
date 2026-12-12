"""Read only the public subset of VRM metadata. Never dump contact fields."""

import hashlib
import json
import struct
from pathlib import Path


def inspect_model(path: Path) -> dict:
    data = path.read_bytes()
    magic, version, size, length, kind = struct.unpack_from("<4sIII4s", data)
    if (magic, version, size, kind) != (b"glTF", 2, len(data), b"JSON"):
        raise ValueError("Expected GLB 2 with JSON first")
    gltf = json.loads(data[20:20 + length])
    vrm = gltf["extensions"]["VRMC_vrm"]
    spring = gltf["extensions"]["VRMC_springBone"]
    meta = vrm["meta"]
    presets = vrm["expressions"]["preset"]
    return dict(
        sha256=hashlib.sha256(data).hexdigest(), bytes=size, spec=vrm["specVersion"],
        generator=gltf["asset"]["generator"], materials=len(gltf["materials"]),
        triangles=sum(gltf["accessors"][p["indices"]]["count"] // 3
                      for m in gltf["meshes"] for p in m["primitives"]),
        bones=len(vrm["humanoid"]["humanBones"]), look_at=vrm["lookAt"]["type"],
        springs={k: len(spring[k]) for k in ("colliders", "colliderGroups", "springs")},
        presets=list(presets), custom=list(vrm["expressions"].get("custom", {})),
        overrides={k: [a for a, b in x.items() if a.startswith("override") and b != "none"]
                   for k, x in presets.items()},
        has_contact=bool(meta.get("contactInformation")), has_extra_terms=bool(meta.get("otherLicenseUrl")),
        license={k: meta[k] for k in ("licenseUrl", "avatarPermission", "commercialUsage",
                                       "creditNotation", "modification", "allowRedistribution")})


if __name__ == "__main__":
    model = Path(__file__).resolve().parents[1] / "unity/Yining-Ever-With-You/Assets/Models/Characters/ShenYining/ShenYining.vrm"
    print(json.dumps(inspect_model(model), indent=2))
