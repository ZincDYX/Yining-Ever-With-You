"""Review, validate and push just the authored settings on an existing feature branch."""
import re
import subprocess
import sys

from release_audit import ORIGIN, PRIVATE, ROOT, scan

sys.path.insert(0, str(ROOT / "agent/src"))
from yining_agent.story import StoryBook

PATH = "config/story.json"
MESSAGE = "content: update reviewed anniversary story"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf8").strip()


def check_target(branch):
    if not re.fullmatch(r"feat/[a-zA-Z0-9_./-]+", branch):
        raise SystemExit("请在自己的 feat/ 功能分支运行。不会直接推送到 main。")
    if git("remote", "get-url", "origin") != ORIGIN or git("remote", "get-url", "--push", "--all", "origin") != ORIGIN:
        raise SystemExit("远端仓库不符合预期，已停止。")
    for role in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        if "@users.noreply.github.com>" not in git("var", role):
            raise SystemExit("请为本项目设置 GitHub noreply 提交邮箱。")
    if git("diff", "--cached", "--name-only") or git("diff", "--name-only") not in ("", PATH):
        raise SystemExit("请先单独处理其他修改或暂存内容。")
    ref = "refs/heads/" + branch
    head = git("ls-remote", "origin", ref).split()
    if not head:
        raise SystemExit("请先由开发者推送功能分支，避免将未经检查的提交一起公开。")
    if git("merge-base", head[0], "HEAD") != head[0]:
        raise SystemExit("队友已更新远端分支，请先合并。")
    # A failed network push may leave one reviewed commit. Never publish
    # intermediate drafts hidden by a cumulative diff against the remote.
    if git("rev-parse", "HEAD") != head[0]:
        if (git("show", "-s", "--format=%P", "HEAD") != head[0]
                or git("show", "-s", "--format=%B", "HEAD") != MESSAGE
                or git("diff", "--name-only", head[0], "HEAD") != PATH
                or git("diff", "--name-only")):
            raise SystemExit("存在未推送的历史或新修改，请先检查旧提交，避免一起公开。")
    return head[0]


def main():
    branch = git("branch", "--show-current")
    upstream = check_target(branch)
    content = (ROOT / PATH).read_bytes()
    StoryBook.model_validate_json(content)
    if PRIVATE.search(content):
        raise SystemExit("定稿中可能包含联系方式、密钥或本机路径，请先检查。")
    diff = git("diff", "--no-ext-diff", upstream, "--", PATH)
    if not diff:
        print("没有需要公开的定稿变更。")
        return
    print(f"目标是公开仓库 {ORIGIN} 的 {branch} 分支。请确认下方内容可以公开。")
    print(diff)
    if input("输入 PUSH 确认提交并推送，其他输入均取消\n").strip() != "PUSH":
        return
    if ((ROOT / PATH).read_bytes() != content or git("branch", "--show-current") != branch
            or check_target(branch) != upstream or git("diff", "--no-ext-diff", upstream, "--", PATH) != diff):
        raise SystemExit("定稿或分支已变化，请重新预览。")
    if git("diff", "--name-only") == PATH:
        git("commit", "-m", MESSAGE, "--", PATH)
    approved = git("rev-parse", "HEAD")
    if (scan(branch=branch) or (ROOT / PATH).read_bytes() != content
            or check_target(branch) != upstream or git("rev-parse", "HEAD") != approved
            or git("diff", "--no-ext-diff", upstream, approved, "--", PATH) != diff):
        raise SystemExit("审查未通过，未推送。")
    git("push", "origin", approved + ":refs/heads/" + branch)
    print("定稿已推送到 " + branch + "。合并到 main 需另开 Pull Request。")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError):
        raise SystemExit("请检查项目环境、网络、分支和定稿格式。未确认远端同步完成。")
