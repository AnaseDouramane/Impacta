from conftest import call
from helpers import GitRepo


def test_status_of_a_fresh_map(repo: GitRepo) -> None:
    status = call(repo, "map_status")
    assert status["usable"] is True
    assert status["tests"] == 11
    assert status["advice"] == "The map is usable."


def test_status_without_map(git_repo: GitRepo) -> None:
    git_repo.write("pyproject.toml", "[project]\nname = 'x'\n")
    git_repo.commit()
    status = call(git_repo, "map_status")
    assert status == {
        "exists": False,
        "usable": False,
        "advice": "No coverage map. Run `impacta map build` once for line-level selection.",
    }


def test_status_on_another_history(repo: GitRepo) -> None:
    # The map compares file contents, so it stays usable on any branch.
    repo.git("checkout", "--quiet", "--orphan", "other")
    repo.commit("rewrite")
    status = call(repo, "map_status")
    assert status["usable"] is True
    assert status["advice"] == "The map is usable."
