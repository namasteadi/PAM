"""Regression test for case-insensitive Git trailer stripping in describe_commit."""

import subprocess

from pam.sources import git as git_source


def test_describe_commit_drops_mixed_case_co_authored_by_trailers(tmp_path):
    repo = tmp_path / "trailer-repo"
    repo.mkdir()

    def run_git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)

    run_git("init")
    run_git("config", "user.name", "Test User")
    run_git("config", "user.email", "test@example.com")
    (repo / "hello.txt").write_text("hi\n", encoding="utf-8")
    run_git("add", ".")
    run_git(
        "commit",
        "-m",
        "Check trailer casing",
        "-m",
        (
            "Keep this context line.\n\n"
            "Co-Authored-By: Alice <alice@example.com>\n"
            "Reviewed-By: Bob <bob@example.com>\n"
            "Signed-off-by: Carol <carol@example.com>"
        ),
    )

    entry = git_source.describe_commit(str(repo))
    assert "Keep this context line." in entry["text"]
    assert "Co-Authored-By" not in entry["text"]
    assert "Reviewed-By" not in entry["text"]
    assert "Signed-off-by" not in entry["text"]
