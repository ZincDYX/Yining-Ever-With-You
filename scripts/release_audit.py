"""Fail closed on unexpected outgoing paths, changed model, or likely secrets."""

import gzip
import hashlib
import re
import subprocess
import sys
from pathlib import Path

from audit_model import inspect_model

ROOT = Path(__file__).resolve().parents[1]
MODEL = "unity/Yining-Ever-With-You/Assets/Models/Characters/ShenYining/ShenYining.vrm"
EXPECTED = "eaa6ac880a09de64efe9e2d39bcea3ec5e631325a52ede4bb8273199d774db47"
# Reviewed Unity bake. Keep old digests for history scans when a new bake is approved.
NAVMESH = "unity/Yining-Ever-With-You/Assets/Scenes/YiningDemo/NavMesh-Navigation.asset"
REVIEWED_BAKES = {
    "1df7c3c5bc73864b4277514b1bc05cd572b9ef540d2fb1239f48d901034da1e9",  # original table
    "cf2292c3fb92ce73003da736698d20b3b86d8864c06b74546b85d09ed7c82818",  # bedroom
    "88406acff9450db8802aad1e2d695dcbc7ad7c6f54e892093796a6072383dbfc",  # compact bedroom
    "88f9cc3144160f36ed75f45d0ff61f1391233598cd77a59598cd075434f8fcc0",  # continuous path to bedside
}
# Original production textures. Exact digests include the C2PA signing chain
# (the issuer's public CA contact appears in the certificate).
REVIEWED_ART = {
    "unity/Yining-Ever-With-You/Assets/Environment/EveningCampus.png":
        "1ac68882e0a45882c1948a16f6cb2e1c54a208b85623b943f42a831d67434f6f",
    "unity/Yining-Ever-With-You/Assets/Environment/AfterTone.png":
        "2a023a75cc9bb67514d9e3bb59638437fef77d95c2e87b6a3661ce7db4fe770b",
}
ORIGIN = "https://github.com/ZincDYX/Yining-Ever-With-You.git"
FORBIDDEN = re.compile(
    r"(?i)(^|/)(library|temp|obj|logs|usersettings|runtime|builds?|\.venv|\.vscode|\.idea|"
    r"__pycache__|\.pytest_cache|\.vs)/|(^|/)\.env(?!\.example$)|"
    r"\.(?:db.*|sqlite.*|log|zip|vroid.*|fbx|blend|unitypackage|wav|mp3|mp4|docx|pptx|exe|dll|"
    r"pfx|pem|key|slnx?|csproj|vrm)$|winter_accessory_set_")
PRIVATE = re.compile(
    rb"(?i)(?:[a-z]:[\\/]+(?:Users|Desktop|Miniforge|softwares|python\d|Git)[\\/]|"
    rb"[\w.+-]+@[\w.-]+\.[a-z]{2,}|-----BEGIN [\w ]*PRIVATE KEY-----|"
    rb"(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{18,}|"
    rb"AKIA[A-Z0-9]{16}|(?:api_key|password|access_token)\s*[=:]\s*['\"][\w\-]{12,})")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def screenshot(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos = 8
    chunks = []
    while pos < len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        chunks.append(data[pos + 4:pos + 8])
        pos += length + 12
    return (pos == len(data) and chunks[0:1] == [b"IHDR"] and chunks[-1:] == [b"IEND"]
            and set(chunks) == {b"IHDR", b"IDAT", b"IEND"})


def check_public_tree(issues):
    """Apply today's publication rules to HEAD, never to past file lists."""
    paths = git("ls-tree", "-rz", "--name-only", "HEAD")
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin", "-z"],
        cwd=ROOT, input=paths, stdout=subprocess.PIPE,
    )
    # Exit 1 means no matches. Treat errors as failed checks.
    if ignored.returncode not in (0, 1):
        issues.append("git check-ignore failed")
    for name in ignored.stdout.decode().split("\0"):
        if name:
            issues.append("ignored file tracked in HEAD " + name)


def scan(*, branch="main"):
    issues = []
    if git("remote", "get-url", "origin").decode().strip() != ORIGIN:
        issues.append("unexpected remote")
    if git("remote", "get-url", "--push", "--all", "origin").decode().splitlines() != [ORIGIN]:
        issues.append("unexpected push URL")
    if PRIVATE.search(git("log", "HEAD", "--format=%B")):
        issues.append("check commit messages")
    check_public_tree(issues)
    if git("rev-parse", "--show-object-format").strip() != b"sha1":
        issues.append("unexpected object format")
    if git("branch", "--show-current").decode().strip() != branch:
        issues.append("run the release audit on " + branch)
    if git("status", "--porcelain"):
        issues.append("working tree not clean")
    for address in git("log", "HEAD", "--format=%ae%n%ce").splitlines():
        if not address.endswith(b"@users.noreply.github.com"):
            issues.append("non-private git identity")
    # Historical screenshots and traces still undergo metadata and privacy checks.
    files = set()
    commits = git("rev-list", "HEAD").splitlines()
    for commit in commits:
        for line in git("ls-tree", "-rz", commit).split(b"\0"):
            if not line:
                continue
            header, path = line.split(b"\t", 1)
            mode, kind, oid = header.split()
            name = path.decode()
            if kind != b"blob" or mode == b"120000":
                issues.append("unexpected link " + name)
            if name != MODEL and FORBIDDEN.search(name):
                issues.append("review path " + name)
            files.add((oid, name))
    batch = subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    for oid, name in sorted(files):
        batch.stdin.write(oid + b"\n")
        batch.stdin.flush()
        length = int(batch.stdout.readline().split()[-1])
        data = batch.stdout.read(length)
        batch.stdout.read(1)
        if name == MODEL:
            if hashlib.sha256(data).hexdigest() != EXPECTED:
                issues.append("model changed")
            size = int.from_bytes(data[12:16], "little")
            data = data[20:20 + size]
        elif name == NAVMESH:
            if hashlib.sha256(data).hexdigest() not in REVIEWED_BAKES:
                issues.append("review changed navigation bake " + name)
        elif name.endswith(".jsonl.gz"):
            data = gzip.decompress(data)
        elif name.endswith(".png"):
            if name in REVIEWED_ART:
                if hashlib.sha256(data).hexdigest() != REVIEWED_ART[name]:
                    issues.append("review changed artwork " + name)
            elif not name.startswith("docs/images/") or not screenshot(data):
                issues.append("unexpected screenshot " + name)
            continue
        elif b"\0" in data or data.startswith(b"version https://git-lfs"):
            issues.append("review binary " + name)
        if PRIVATE.search(data):
            issues.append("review content " + name + " @ " + oid[:9].decode())
    batch.stdin.close()
    if batch.wait(timeout=10):
        issues.append("git cat-file failed")
    if inspect_model(ROOT / MODEL)["sha256"] != EXPECTED:
        issues.append("working model mismatch")
    print(f"Scanned {len(commits)} commits and {len(files)} distinct file revisions")
    for issue in sorted(set(issues)):
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    sys.exit(scan())
