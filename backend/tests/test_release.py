"""Exercise the release helper entirely inside a disposable local repository."""

import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def helper(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import release

    readme = release.README_PATH.read_bytes()
    monkeypatch.setattr(release, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(release, "README_PATH", tmp_path / "README.md")
    # Do not inherit the developer's signing settings, hooks or repository.
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    subprocess.run(["git", "init", "-b", "develop"], cwd=tmp_path, check=True)
    release.git("config", "user.name", "Test")
    release.git("config", "user.email", "test@example.org")
    release.README_PATH.write_bytes(readme)
    release.git("add", "README.md")
    release.git("commit", "-m", "initial")
    return release


def test_semver_order_and_validation(helper):
    tags = ["v0.11.1", "v0.11.1-rc.10", "v0.11.1-rc.2", "v0.10.11"]
    for tag in [*tags, "v1.0.0-rc.01", "v01.0.0"]:
        helper.git("tag", tag)
    assert helper.list_version_tags() == tags
    assert helper.Version.parse("v1.0.0-alpha..1") is None


def test_analyse_and_previews_leave_checkout_and_dirty_files_alone(helper):
    helper.git("tag", "v0.11.1")
    helper.git("commit", "--allow-empty", "-m", "feat: public dashboards")
    helper.git("checkout", "-b", "other", "v0.11.1")
    before = helper.README_PATH.read_bytes() + b"\nlocal edits\n"
    helper.README_PATH.write_bytes(before)
    analysis = helper.analyse()
    assert analysis.suggested_version.tag() == "v0.12.0"
    assert helper.main(["update-readme", "--dry-run"]) == 0
    assert helper.main(["release", "--dry-run"]) == 0
    assert helper.current_branch() == "other"
    assert helper.list_version_tags() == ["v0.11.1"]
    assert helper.README_PATH.read_bytes() == before


def test_real_release_stops_when_fetch_fails(helper):
    helper.git("checkout", "-b", "other")
    with pytest.raises(helper.CmdError, match="fetch"):
        helper.analyse(update_working_copy=True)
    assert helper.current_branch() == "other"


@pytest.fixture
def local_origin(helper):
    # Keep the mock remote inside .git so it never dirties the checkout.
    remote = helper.REPO_ROOT / ".git" / "remote.git"
    helper.git("init", "--bare", str(remote))
    helper.git("remote", "add", "origin", str(remote))
    helper.git("tag", "v0.11.1")
    helper.git("push", "origin", "develop", "develop:master", "--tags")
    helper.git("commit", "--allow-empty", "-m", "feat: export the leaderboard")
    return helper


def test_release_requires_cli_auth_before_pushing(local_origin, monkeypatch):
    helper = local_origin
    before = helper.git("ls-remote", "origin")

    def signed_out(*args):
        assert args[:2] == ("auth", "status")
        raise helper.CmdError("signed out")

    monkeypatch.setattr(helper, "gh", signed_out)
    assert helper.main(["release", "--yes"]) == 1
    assert helper.git("ls-remote", "origin") == before
    assert helper.list_version_tags() == ["v0.11.1"]
    assert helper.working_tree_clean()


def test_concurrent_tag_does_not_publish_master(local_origin, monkeypatch):
    helper = local_origin
    before = helper.git("ls-remote", "origin", "refs/heads/master")
    original_run = helper.run

    def run(args, **kwargs):
        if args[0] == "gh":
            assert args[1:3] == ["auth", "status"]
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args[:3] == ["git", "tag", "-a"]:
            # A second publisher created our chosen tag since the last fetch.
            original_run(["git", "push", "origin", "v0.11.1:refs/tags/v0.12.0"])
        return original_run(args, **kwargs)

    monkeypatch.setattr(helper, "run", run)
    assert helper.main(["release", "--yes"]) == 1
    assert helper.git("ls-remote", "origin", "refs/heads/master") == before


def test_release_publishes_matching_commit_and_notes_to_local_origin(local_origin, monkeypatch):
    helper = local_origin
    original_run = helper.run
    calls = []

    def run(args, **kwargs):
        if args[0] != "gh":
            return original_run(args, **kwargs)
        calls.append(args[1:3])
        if args[1] == "release":
            assert args[3] == "v0.12.0"
            assert "--verify-tag" in args
            notes = Path(args[args.index("--notes-file") + 1]).read_text(encoding="utf-8")
            assert "feat: export the leaderboard" in notes
            assert "rcon_server_manager:0.12.0" in notes
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(helper, "run", run)
    assert helper.main(["release", "--yes"]) == 0
    assert calls == [["auth", "status"], ["release", "create"]]
    assert helper.current_branch() == "develop"
    assert helper.working_tree_clean()
    assert helper.git("rev-parse", "origin/master") == helper.git("rev-parse", "v0.12.0^{}")
    assert helper.git("ls-remote", "origin", "refs/tags/v0.12.0").split()[0] == helper.git(
        "rev-parse", "v0.12.0"
    )
    assert "- Export the leaderboard" in helper.git("show", "origin/develop:README.md")
