"""The commit and push checks in .githooks: this repo is public, so nothing private and no junk may leave."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent / ".githooks"
PRIVATE, PUBLIC = "someone.private@example.com", "123+someone@users.noreply.github.com"
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture
def repo(tmp_path):
    """A small repo with the hooks on. Like on the author's PC, the global address is private, the repo's is not."""
    (tmp_path / "gitconfig").write_text(f"[user]\n name = S\n email = {PRIVATE}\n[init]\n defaultBranch = main\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # LC_ALL=C on purpose: there, the grep of Git for Windows crashes on "grep -iF", and a first version of the push
    # check took that crash for "nothing found".
    env |= {"GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"}
    work = tmp_path / "work"
    work.mkdir()

    def git(*args, ok=True):
        r = subprocess.run(["git", *args], cwd=work, env=env, capture_output=True, text=True, encoding="utf-8")
        assert not ok or r.returncode == 0, r.stderr
        return r

    def commit(files: dict[str, str], ok=True):
        for name, text in files.items():
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            (work / name).write_text(text, encoding="utf-8")
            git("add", "-f", "--", name)
        r = git("commit", "-m", "a change", ok=ok)
        if r.returncode:
            git("reset", "-q", "--", *files)
        return r

    git("init", "-q")
    git("config", "user.email", PUBLIC)
    git("config", "core.hooksPath", HOOKS.as_posix())
    repo.git, repo.commit = git, commit
    return repo


def test_an_ordinary_commit_goes_through(repo):
    repo.commit({"backend/a.py": "x = 1\n", "tests/__init__.py": "", ".env.example": "OPENROUTER_API_KEY=\n",
                 "tests/t.py": "KEY = 'sk-test-not-real'\n"})


def test_private_files_stay_here(repo):
    repo.commit({"a.txt": "a\n"})
    for name in (".env", "sub/.env.local", "data/sessions/s.json", "reports/idea.md"):
        r = repo.commit({name: "hello\n"}, ok=False)
        assert r.returncode and "private files" in r.stderr and name in r.stderr, name


def test_a_key_is_stopped_and_never_shown(repo):
    for start in ("sk-or-" + "v1-", "sk-" + "ant-", "AI" + "za", "gh" + "p_", "freellmapi" + "-"):
        key = start + "a1B2" * 10
        r = repo.commit({"notes.md": f"my key: {key}\n"}, ok=False)
        assert r.returncode and "API key" in r.stderr and "notes.md" in r.stderr, start
        assert key not in r.stderr + r.stdout


def test_the_private_address_is_stopped_in_files_and_as_author(repo):
    r = repo.commit({"notes.md": f"mail {PRIVATE.upper()}\n"}, ok=False)
    assert r.returncode and "private email" in r.stderr and PRIVATE not in r.stderr.lower()
    repo.git("config", "--unset", "user.email")  # as in a fresh clone: git falls back to the global address
    r = repo.commit({"a.txt": "a\n"}, ok=False)
    assert r.returncode and "private email" in r.stderr


def test_empty_junk_files_are_stopped(repo):
    r = repo.commit({"a.txt": "a\n", "{j.verdict": ""}, ok=False)
    assert r.returncode and "empty files" in r.stderr and "{j.verdict" in r.stderr


def test_history_with_the_private_address_is_not_pushed(repo, tmp_path):
    repo.git("init", "-q", "--bare", (tmp_path / "remote.git").as_posix())
    repo.git("remote", "add", "origin", (tmp_path / "remote.git").as_posix())
    repo.commit({"a.txt": "a\n"})
    repo.git("push", "-q", "origin", "main")
    repo.git("checkout", "-q", "-b", "backup/old")
    repo.git("-c", f"user.email={PRIVATE}", "commit", "--no-verify", "--allow-empty", "-m", "an old commit")
    repo.git("-c", f"user.email={PUBLIC}", "commit", "--allow-empty", "-m", "a clean one on top")
    r = repo.git("push", "-q", "origin", "backup/old", ok=False)
    assert r.returncode and "private email" in r.stderr
    assert "backup" not in repo.git("ls-remote", "origin").stdout
    repo.git("checkout", "-q", "main")
    repo.git("push", "-q", "origin", "main:other")  # clean history still goes through


def test_a_check_that_breaks_lets_nothing_through(repo, tmp_path):
    broken = ("-c", "grep.patternType=nonsense")  # git's own search fails with this
    (tmp_path / "work" / "a.txt").write_text("a\n")
    repo.git("add", "a.txt")
    assert "check itself failed" in repo.git(*broken, "commit", "-m", "x", ok=False).stderr
    repo.git("commit", "-m", "x")
    repo.git("init", "-q", "--bare", (tmp_path / "remote.git").as_posix())
    repo.git("remote", "add", "origin", (tmp_path / "remote.git").as_posix())
    assert "check itself failed" in repo.git(*broken, "push", "-q", "origin", "main", ok=False).stderr
    assert repo.git("ls-remote", "origin").stdout == ""
