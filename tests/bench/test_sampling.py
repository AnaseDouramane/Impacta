from helpers import GitRepo
from impacta_bench.manifest import RepoSpec
from impacta_bench.sampling import candidate_commits, sample_commits


def _history(repo: GitRepo) -> list[str]:
    repo.write("src/pkg/a.py", "A = 0\n")
    repo.write("src/pkg/b.py", "B = 0\n")
    repo.write("tests/test_a.py", "def test_a() -> None:\n    pass\n")
    repo.commit("initial")
    shas = []
    for index in range(1, 11):
        repo.write("src/pkg/a.py", f"A = {index}\n")
        shas.append(repo.commit(f"edit a {index}"))
    repo.write("docs/notes.md", "notes\n")
    repo.commit("docs only")
    repo.write("tests/test_a.py", "def test_a() -> None:\n    assert True\n")
    repo.commit("tests only")
    repo.write("src/pkg/c.py", "C = 0\n")
    repo.commit("new file only")
    return shas


def test_candidates_modify_source_files(git_repo: GitRepo) -> None:
    edits = _history(git_repo)
    spec = RepoSpec(name="x", url="", ref=git_repo.git("rev-parse", "HEAD"))
    candidates = candidate_commits(git_repo.root, spec)
    assert [c.sha for c in candidates] == list(reversed(edits))
    first = candidates[-1]
    assert first.source_files == ("src/pkg/a.py",)
    assert first.subject == "edit a 1"
    assert first.parent == git_repo.git("rev-parse", f"{first.sha}~1")


def test_sampling_is_even_and_deterministic(git_repo: GitRepo) -> None:
    _history(git_repo)
    spec = RepoSpec(name="x", url="", ref=git_repo.git("rev-parse", "HEAD"))
    sample = sample_commits(git_repo.root, spec, 5)
    assert [c.subject for c in sample] == [
        "edit a 10",
        "edit a 8",
        "edit a 6",
        "edit a 4",
        "edit a 2",
    ]
    assert sample == sample_commits(git_repo.root, spec, 5)
    assert len(sample_commits(git_repo.root, spec, 50)) == 10
    assert sample_commits(git_repo.root, spec, 0) == []
