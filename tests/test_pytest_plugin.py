import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import GitRepo, copy_sample_project, edit_line, sample_repo_with_map


@pytest.fixture
def repo(git_repo: GitRepo) -> GitRepo:
    return sample_repo_with_map(git_repo)


def _pytest(repo: GitRepo, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=repo.root,
        capture_output=True,
        text=True,
        check=False,
    )


def test_plugin_is_inert_without_the_flag(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    result = _pytest(repo, "-q")
    assert "11 passed" in result.stdout, result.stdout


def test_runs_only_affected_tests(repo: GitRepo) -> None:
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    result = _pytest(repo, "--impacta")
    assert (
        "impacta: 1 selected, 10 deselected; 1 file(s) changed since the last recorded run"
        in result.stdout
    )
    assert "1 passed, 10 deselected" in result.stdout, result.stdout


def test_selected_count_leaves_out_tests_other_options_deselect(repo: GitRepo) -> None:
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    result = _pytest(repo, "--impacta", "-k", "no_test_has_this_name")
    assert "impacta: 0 selected" in result.stdout, result.stdout


def test_failing_selected_test_fails_the_run(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 6, '    return f"{cents}"')
    result = _pytest(repo, "--impacta")
    assert result.returncode == 1
    assert "2 failed" in result.stdout, result.stdout


def test_full_suite_when_dependencies_change(repo: GitRepo) -> None:
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text(encoding="utf-8").replace(">=3.11", ">=3.11,<4"))
    result = _pytest(repo, "--impacta")
    assert "impacta: running the full suite" in result.stdout
    assert "11 passed" in result.stdout


def test_base_option(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    edit_line(
        repo.root / "src/shop/utils/strings.py", 5, '    return text.lower().replace(" ", "-")'
    )
    repo.commit("simpler slugify")
    result = _pytest(repo, "--impacta", f"--impacta-base={base}")
    assert "deselected" in result.stdout
    assert "passed" in result.stdout or "failed" in result.stdout


# Without git, without a map, without configuration: the way most people start.


@pytest.fixture
def plain(tmp_path: Path) -> Path:
    """The sample project in a plain directory: no git, no coverage map."""
    return copy_sample_project(tmp_path / "project")


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_first_run_records_the_map_and_the_next_runs_nothing(plain: Path) -> None:
    first = _run(plain, "--impacta")
    assert "no coverage map yet" in first.stdout
    assert "11 passed" in first.stdout
    second = _run(plain, "--impacta")
    assert "0 selected, 11 deselected" in second.stdout
    assert second.returncode == 0  # nothing to run is a success


def test_changes_are_found_without_git(plain: Path) -> None:
    _run(plain, "--impacta")
    _edit(plain / "src/shop/money.py", "cents / 100:.2f", "cents / 100:,.2f")
    result = _run(plain, "--impacta")
    assert "2 passed, 9 deselected" in result.stdout, result.stdout
    assert "0 selected" in _run(plain, "--impacta").stdout  # the map moved forward


def test_failing_tests_run_first_until_they_pass(plain: Path) -> None:
    _run(plain, "--impacta")
    _edit(plain / "src/shop/money.py", 'f"€{cents', 'f"EUR {cents')
    assert "2 failed" in _run(plain, "--impacta").stdout
    again = _run(plain, "--impacta")
    assert "2 failed, 9 deselected" in again.stdout  # nothing changed, still failing
    _edit(plain / "src/shop/money.py", 'f"EUR {cents', 'f"€{cents')
    assert "2 passed, 9 deselected" in _run(plain, "--impacta").stdout
    assert "0 selected" in _run(plain, "--impacta").stdout


def test_tests_left_out_with_k_stay_owed_a_run(plain: Path) -> None:
    _run(plain, "--impacta")
    _edit(plain / "src/shop/money.py", "cents / 100:.2f", "cents / 100:,.2f")
    narrowed = _run(plain, "--impacta", "-k", "receipt")
    assert "1 passed" in narrowed.stdout
    assert "will run again next time" in narrowed.stdout
    rest = _run(plain, "--impacta")
    assert "1 passed, 10 deselected" in rest.stdout, rest.stdout


def test_tests_a_stop_never_reached_stay_owed_a_run(plain: Path) -> None:
    _run(plain, "--impacta")
    _edit(plain / "src/shop/money.py", 'f"€{cents', 'f"EUR {cents')
    stopped = _run(plain, "--impacta", "-x")
    assert "1 failed" in stopped.stdout
    assert "2 failed" in _run(plain, "--impacta").stdout


def test_new_and_deleted_tests(plain: Path) -> None:
    _run(plain, "--impacta")
    new = plain / "tests/test_new.py"
    new.write_text(
        "from shop.money import format_price\n\n\n"
        "def test_zero() -> None:\n    assert format_price(0) == '€0.00'\n\n\n"
        "def test_one() -> None:\n    assert format_price(100) == '€1.00'\n",
        encoding="utf-8",
    )
    assert "2 passed, 11 deselected" in _run(plain, "--impacta").stdout
    _edit(new, "def test_one() -> None:\n    assert format_price(100) == '€1.00'\n", "")
    assert "0 selected" in _run(plain, "--impacta").stdout
    _edit(plain / "src/shop/money.py", "cents / 100:.2f", "cents / 100:,.2f")
    after = _run(plain, "--impacta")
    assert "3 passed" in after.stdout, after.stdout  # test_one is gone, not asked for
    assert "ERROR" not in after.stdout


def test_xdist(plain: Path) -> None:
    pytest.importorskip("xdist")
    _run(plain, "--impacta", "-n", "2")
    _edit(plain / "src/shop/money.py", "cents / 100:.2f", "cents / 100:,.2f")
    result = _run(plain, "--impacta", "-n", "2")
    assert "2 passed" in result.stdout, result.stdout
    assert "0 selected" in _run(plain, "--impacta").stdout


def test_impacta_all_runs_everything_and_records(plain: Path) -> None:
    _run(plain, "--impacta")
    _edit(plain / "src/shop/money.py", "cents / 100:.2f", "cents / 100:,.2f")
    assert "11 passed" in _run(plain, "--impacta-all").stdout
    assert "0 selected" in _run(plain, "--impacta").stdout


def test_a_narrowed_first_run_owes_the_rest(plain: Path) -> None:
    _run(plain, "--impacta", "tests/test_money.py")
    rest = _run(plain, "--impacta")
    assert "9 passed" in rest.stdout, rest.stdout  # every test that never ran
    assert "0 selected" in _run(plain, "--impacta").stdout


def test_named_environments_keep_separate_maps(plain: Path) -> None:
    _run(plain, "--impacta", "--impacta-env", "one")
    assert "no coverage map yet" in _run(plain, "--impacta", "--impacta-env", "two").stdout
    assert "0 selected" in _run(plain, "--impacta", "--impacta-env", "one").stdout
    assert (plain / ".impacta/map-one.sqlite").is_file()


def test_selects_only_alongside_pytest_cov(plain: Path) -> None:
    pytest.importorskip("pytest_cov")
    _run(plain, "--impacta")
    _edit(plain / "src/shop/money.py", "cents / 100:.2f", "cents / 100:,.2f")
    result = _run(plain, "--impacta", "--cov=src", "-p", "no:randomly")
    assert "pytest-cov is measuring" in result.stdout
    assert "2 passed" in result.stdout
    assert "2 passed" in _run(plain, "--impacta").stdout  # the map was left as it was


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs os.fork")
def test_tests_that_fork_do_not_break_the_map(plain: Path) -> None:
    (plain / "tests/test_fork.py").write_text(
        "import multiprocessing\n"
        "import sqlite3\n\n"
        "from shop.money import format_price\n\n\n"
        "def child(path):\n"
        "    with sqlite3.connect(path) as db:\n"
        "        db.execute('create table if not exists t (x)')\n"
        "        db.execute('insert into t values (?)', (format_price(100),))\n\n\n"
        "def test_child_process(tmp_path):\n"
        "    path = str(tmp_path / 'child.db')\n"
        "    context = multiprocessing.get_context('fork')\n"
        "    for _ in range(3):\n"
        "        process = context.Process(target=child, args=(path,))\n"
        "        process.start()\n"
        "        process.join()\n"
        "        assert process.exitcode == 0\n"
        "    assert format_price(100) == '€1.00'\n",
        encoding="utf-8",
    )
    first = _run(plain, "--impacta")
    assert "12 passed" in first.stdout, first.stdout
    assert "could not update" not in first.stdout
    assert "0 selected" in _run(plain, "--impacta").stdout


def test_tests_a_plugin_replaces_while_collecting_are_not_owed(plain: Path) -> None:
    """Like SQLAlchemy, which turns each test class into one class per database."""
    (plain / "tests/conftest.py").write_text(
        "import pytest\n\n\n"
        "def pytest_collection_modifyitems(session, config, items):\n"
        "    kept = []\n"
        "    for item in items:\n"
        "        cls = item.getparent(pytest.Class)\n"
        "        if cls is None or not cls.name.startswith('TestPerDb'):\n"
        "            kept.append(item)\n"
        "            continue\n"
        "        if cls.name.endswith('_sqlite'):\n"
        "            continue\n"
        "        sub = type(cls.name + '_sqlite', (cls.cls,), {})\n"
        "        setattr(item.module, sub.__name__, sub)\n"
        "        made = pytest.Class.from_parent(cls.parent, name=sub.__name__, obj=sub)\n"
        "        kept.extend(\n"
        "            i for i in made.collect() if i.name == item.name\n"
        "        )\n"
        "    items[:] = kept\n",
        encoding="utf-8",
    )
    (plain / "tests/test_per_db.py").write_text(
        "from shop.money import format_price\n\n\n"
        "class TestPerDb:\n"
        "    def test_price(self):\n"
        "        assert format_price(100) == '€1.00'\n",
        encoding="utf-8",
    )
    first = _run(plain, "--impacta")
    assert "12 passed" in first.stdout, first.stdout
    assert "will run again" not in first.stdout, first.stdout
    assert "0 selected" in _run(plain, "--impacta").stdout


def test_editing_comments_selects_nothing(plain: Path) -> None:
    assert "11 passed" in _run(plain, "--impacta").stdout
    money = plain / "src/shop/money.py"
    text = money.read_text(encoding="utf-8")
    money.write_text(
        "# Prices.\n"
        + text.replace("    return round", "    # Round half to even.\n    return round")
        + "\n\n# The end.\n",
        encoding="utf-8",
    )
    assert "0 selected" in _run(plain, "--impacta").stdout


_CLI = """import sys


def shout(text):
    return text.upper() + "!"


def main():
    print(shout(sys.argv[1]))


if __name__ == "__main__":
    main()
"""


def _subprocess_project(plain: Path) -> None:
    (plain / "src/shop/cli.py").write_text(_CLI, encoding="utf-8")
    (plain / "tests/test_cli.py").write_text(
        "import os\n"
        "import subprocess\n"
        "import sys\n\n\n"
        "def run_cli(*args):\n"
        "    env = dict(os.environ, PYTHONPATH='src')\n"
        "    return subprocess.run(\n"
        "        [sys.executable, '-m', 'shop.cli', *args],\n"
        "        capture_output=True, text=True, env=env, check=True,\n"
        "    ).stdout\n\n\n"
        "def test_cli_shouts():\n"
        "    assert run_cli('hi') == 'HI!\\n'\n",
        encoding="utf-8",
    )


def test_code_run_in_a_subprocess_selects_the_test_that_started_it(plain: Path) -> None:
    _subprocess_project(plain)
    assert "12 passed" in _run(plain, "--impacta").stdout
    assert "0 selected" in _run(plain, "--impacta").stdout
    # shout() only ever runs in the child process.
    # A different length: the same size within one second reuses stale bytecode.
    _edit(plain / "src/shop/cli.py", 'return text.upper() + "!"', 'return text.upper() + "?!"')
    second = _run(plain, "--impacta")
    assert "1 failed" in second.stdout, second.stdout
    assert "test_cli_shouts" in second.stdout


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_code_run_in_a_forked_worker_selects_the_test_that_started_it(plain: Path) -> None:
    (plain / "src/shop/workers.py").write_text(
        "def double(n):\n    return n * 2\n", encoding="utf-8"
    )
    (plain / "tests/test_workers.py").write_text(
        "import multiprocessing\n\n"
        "from shop import workers\n\n\n"
        "def work(n, queue):\n"
        "    queue.put(workers.double(n))\n\n\n"
        "def test_worker_doubles():\n"
        "    context = multiprocessing.get_context('fork')\n"
        "    queue = context.Queue()\n"
        "    process = context.Process(target=work, args=(21, queue))\n"
        "    process.start()\n"
        "    process.join()\n"
        "    assert queue.get(timeout=5) == 42\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout
    # A different length: an edit within the same second and of the same size
    # would leave Python running the old cached bytecode.
    _edit(plain / "src/shop/workers.py", "return n * 2", "return n * 2 + 1")
    second = _run(plain, "--impacta")
    assert "1 failed" in second.stdout, second.stdout
    assert "test_worker_doubles" in second.stdout


@pytest.mark.skipif(
    os.name == "nt", reason="Windows ends a process with terminate() before it can save"
)
def test_a_server_started_by_a_fixture_selects_the_tests_using_it(plain: Path) -> None:
    (plain / "src/shop/server.py").write_text(
        "import sys\n\n\n"
        "def answer(line):\n"
        "    return line.strip()[::-1]\n\n\n"
        "def main():\n"
        "    for line in sys.stdin:\n"
        "        print(answer(line), flush=True)\n\n\n"
        "if __name__ == '__main__':\n"
        "    main()\n",
        encoding="utf-8",
    )
    (plain / "tests/test_server.py").write_text(
        "import os\n"
        "import subprocess\n"
        "import sys\n\n"
        "import pytest\n\n\n"
        "@pytest.fixture(scope='module')\n"
        "def server():\n"
        "    env = dict(os.environ, PYTHONPATH='src')\n"
        "    process = subprocess.Popen(\n"
        "        [sys.executable, '-m', 'shop.server'], env=env, text=True,\n"
        "        stdin=subprocess.PIPE, stdout=subprocess.PIPE,\n"
        "    )\n"
        "    yield process\n"
        "    process.terminate()\n"
        "    process.wait()\n\n\n"
        "def test_server_reverses(server):\n"
        "    server.stdin.write('abc\\n')\n"
        "    server.stdin.flush()\n"
        "    assert server.stdout.readline() == 'cba\\n'\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout
    _edit(plain / "src/shop/server.py", "[::-1]", "[::-1] + '?'")
    second = _run(plain, "--impacta")
    assert "1 failed" in second.stdout, second.stdout
    assert "test_server_reverses" in second.stdout


def test_code_run_in_a_subprocess_is_measured_under_xdist(plain: Path) -> None:
    pytest.importorskip("xdist")
    _subprocess_project(plain)
    assert "12 passed" in _run(plain, "--impacta", "-n", "2").stdout
    _edit(plain / "src/shop/cli.py", 'return text.upper() + "!"', 'return text.upper() + "!?"')
    second = _run(plain, "--impacta", "-n", "2")
    assert "1 failed" in second.stdout, second.stdout


def test_code_run_in_a_spawned_worker_selects_the_test_that_started_it(plain: Path) -> None:
    (plain / "src/shop/workers.py").write_text(
        "def double(n):\n    return n * 2\n", encoding="utf-8"
    )
    (plain / "tests/test_workers.py").write_text(
        "import multiprocessing\n\n"
        "from shop import workers\n\n\n"
        "def test_worker_doubles():\n"
        "    with multiprocessing.get_context('spawn').Pool(1) as pool:\n"
        "        assert pool.apply(workers.double, (21,)) == 42\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout
    _edit(plain / "src/shop/workers.py", "return n * 2", "return n * 2 + 1")
    second = _run(plain, "--impacta")
    assert "1 failed" in second.stdout, second.stdout


def test_tests_outside_the_run_stay_owed_quietly(plain: Path) -> None:
    """pytest tests/unit, in a project whose tests folder also has tests/integration."""
    unit, integration = plain / "tests/unit", plain / "tests/integration"
    unit.mkdir()
    integration.mkdir()
    for test in (plain / "tests").glob("test_*.py"):
        test.rename(unit / test.name)
    (integration / "test_api.py").write_text("def test_api():\n    assert True\n", encoding="utf-8")
    first = _run(plain, "--impacta", "tests/unit")
    assert "11 passed" in first.stdout, first.stdout
    assert "will run again" not in first.stdout
    second = _run(plain, "--impacta", "tests/unit")
    assert second.returncode == 0, second.stdout
    assert "0 selected" in second.stdout, second.stdout
    # The integration test never ran: a run that includes it runs it.
    assert "1 passed" in _run(plain, "--impacta").stdout


def test_child_processes_can_be_left_unmeasured(plain: Path) -> None:
    _subprocess_project(plain)
    pyproject = plain / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8") + "\n[tool.impacta]\nmeasure-children = false\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout
    _edit(plain / "src/shop/cli.py", 'return text.upper() + "!"', 'return text.upper() + "!?"')
    # Not measured: only the import graph, which the test does not show, would know.
    assert "0 selected" in _run(plain, "--impacta").stdout


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_a_pool_of_forked_workers_stopped_by_terminate_does_not_hang(plain: Path) -> None:
    """pytest's own suite: workers stopped with SIGTERM as the pool closes."""
    (plain / "src/shop/workers.py").write_text(
        "def total(n):\n    return sum(range(n))\n", encoding="utf-8"
    )
    (plain / "tests/test_pool.py").write_text(
        "import multiprocessing\n\n"
        "from shop import workers\n\n\n"
        "def test_pool():\n"
        "    with multiprocessing.get_context('fork').Pool(2) as pool:\n"
        "        results = [pool.apply_async(workers.total, [2000]) for _ in range(20)]\n"
        "        assert all(r.get(timeout=10) for r in results)\n",
        encoding="utf-8",
    )
    for _ in range(5):
        env = {
            k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))
        }
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--impacta-all"],
            cwd=plain,
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
        )
        assert "12 passed" in done.stdout, done.stdout


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs sys.monitoring")
@pytest.mark.skipif(os.name == "nt", reason="no fork on Windows")
def test_a_fork_that_starts_another_program_counts_what_the_program_runs(plain: Path) -> None:
    # pexpect forks, then starts the program: the test runs what that program
    # runs (measured on its own), not every line its process had loaded.
    (plain / "src/shop/tool.py").write_text(
        "def hello():\n    return 'hi'\n\n\ndef unused():\n    return 0\n", encoding="utf-8"
    )
    library = plain.parent / "library"  # outside the project, like pexpect
    library.mkdir()
    (library / "spawner.py").write_text(
        "import os\nimport sys\n\n\ndef spawn(code):\n    pid = os.fork()\n    if pid == 0:\n"
        "        os.execv(sys.executable, [sys.executable, '-c', code])\n"
        "    os.waitpid(pid, 0)\n",
        encoding="utf-8",
    )
    (plain / "tests/test_spawn.py").write_text(
        "import sys\nfrom pathlib import Path\n\n"
        "import shop.tool  # loaded here too: the fork copies it\n\n"
        f"sys.path.insert(0, {str(library)!r})\n"
        "import spawner  # noqa: E402\n\n"
        "SOURCE = str(Path(__file__).parents[1] / 'src')\n\n\n"
        "def test_spawns():\n"
        "    spawner.spawn(f'import sys; sys.path.insert(0, {SOURCE!r}); "
        "import shop.tool; shop.tool.hello()')\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout
    _edit(plain / "src/shop/tool.py", "return 0", "return 10")
    untouched = _run(plain, "--impacta", "-vv")
    assert "1 file(s) changed" in untouched.stdout, untouched.stdout
    assert "test_spawns" not in untouched.stdout, untouched.stdout
    _edit(plain / "src/shop/tool.py", "return 'hi'", "return 'hello'")
    run = _run(plain, "--impacta", "-vv")
    assert "test_spawns PASSED" in run.stdout, run.stdout


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs sys.monitoring")
@pytest.mark.skipif(os.name == "nt", reason="no fork on Windows")
@pytest.mark.parametrize(
    "child",
    [
        "spawner.spawn_failing(shop.tool.hello)",  # the start fails, project code runs
        "subprocess.run([sys.executable, '-c', 'pass'], preexec_fn=shop.tool.hello)",
    ],
)
def test_a_fork_that_runs_project_code_before_its_program_counts_that_too(
    plain: Path, child: str
) -> None:
    (plain / "src/shop/tool.py").write_text(
        "def hello():\n    return 'hi'\n\n\ndef unused():\n    return 0\n", encoding="utf-8"
    )
    library = plain.parent / "library"
    library.mkdir()
    (library / "spawner.py").write_text(
        "import os\n\n\ndef spawn_failing(then):\n    pid = os.fork()\n    if pid == 0:\n"
        "        try:\n            os.execv('/nonexistent/program', ['x'])\n"
        "        except OSError:\n            then()\n        os._exit(0)\n"
        "    os.waitpid(pid, 0)\n",
        encoding="utf-8",
    )
    (plain / "tests/test_spawn.py").write_text(
        "import subprocess\nimport sys\n\nimport shop.tool\n\n"
        f"sys.path.insert(0, {str(library)!r})\n"
        "import spawner  # noqa: E402\n\n\n"
        f"def test_spawns():\n    {child}\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout
    _edit(plain / "src/shop/tool.py", "return 0", "return 10")
    assert "test_spawns" not in _run(plain, "--impacta", "-vv").stdout
    _edit(plain / "src/shop/tool.py", "return 'hi'", "return 'hello'")  # only the child ran it
    run = _run(plain, "--impacta", "-vv")
    assert "test_spawns PASSED" in run.stdout, run.stdout


FORKS = """\
import multiprocessing
import os
import time

import pytest

from shop import workers


def forked(run):
    pid = os.fork()
    if pid == 0:
        try:
            run()
        finally:
            os._exit(0)
    os.waitpid(pid, 0)


def stopped_while_running(queue):
    workers.first()
    queue.put(1)
    time.sleep(60)


def test_stopped():
    context = multiprocessing.get_context("fork")
    queue = context.Queue()
    process = context.Process(target=stopped_while_running, args=(queue,))
    process.start()
    queue.get(timeout=20)
    process.kill()
    process.join()


def test_a_fork_of_a_fork():
    forked(lambda: forked(workers.second))


def test_what_the_fork_closes():
    def close_all():
        os.closerange(3, 256)
        workers.third()

    forked(close_all)


def lazily():
    from shop import late

    late.fourth()


def test_a_module_only_the_fork_loads():
    forked(lazily)


@pytest.fixture(scope="module")
def server():
    forked(workers.fifth)


def test_served(server):
    pass


def test_served_too(server):
    pass
"""


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs sys.monitoring")
@pytest.mark.skipif(os.name == "nt", reason="no fork on Windows")
def test_each_line_a_forked_child_runs_is_kept(plain: Path) -> None:
    source = plain / "src/shop/workers.py"
    source.write_text(
        "\n\n".join(
            f"def {n}():\n    return '{n}'\n" for n in ("first", "second", "third", "fifth")
        ),
        encoding="utf-8",
    )
    late = plain / "src/shop/late.py"
    late.write_text("def fourth():\n    return 'fourth'\n", encoding="utf-8")
    (plain / "tests/test_forks.py").write_text(FORKS, encoding="utf-8")
    assert "17 passed" in _run(plain, "--impacta").stdout
    for file, name, tests in (
        (source, "first", {"test_stopped"}),
        (source, "second", {"test_a_fork_of_a_fork"}),
        (source, "third", {"test_what_the_fork_closes"}),
        (late, "fourth", {"test_a_module_only_the_fork_loads"}),
        (source, "fifth", {"test_served", "test_served_too"}),
    ):
        _edit(file, f"return '{name}'", f"return '{name} now'")
        ran = _run(plain, "--impacta", "-vv").stdout
        assert set(re.findall(r"test_forks\.py::(\w+) PASSED", ran)) == tests, ran


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_a_fork_whose_lines_cannot_be_kept_counts_every_line(plain: Path) -> None:
    (plain / "src/shop/tool.py").write_text(
        "def hello():\n    return 'hi'\n\n\ndef unused():\n    return 0\n", encoding="utf-8"
    )
    (plain / "tests/conftest.py").write_text(
        "import impacta.recorder\n\n\ndef full(*args):\n    raise OSError('disk full')\n\n\n"
        "impacta.recorder._ForkedLines._more_room = full\n",
        encoding="utf-8",
    )
    (plain / "tests/test_fork.py").write_text(
        "import os\n\nimport shop.tool\n\n\ndef test_forks():\n    pid = os.fork()\n"
        "    if pid == 0:\n        os._exit(0)\n    os.waitpid(pid, 0)\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout
    _edit(plain / "src/shop/tool.py", "return 0", "return 10")
    run = _run(plain, "--impacta", "-vv")
    assert "test_forks PASSED" in run.stdout, run.stdout


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="needs sys.monitoring")
def test_a_child_is_not_measured_with_sys_monitoring(plain: Path) -> None:
    # It moves where pdb stops in the child: pytest's own debugger tests time out.
    (plain / "tests/test_child.py").write_text(
        "import subprocess\nimport sys\n\n\ndef test_child():\n"
        "    out = subprocess.run([sys.executable, '-c', 'import sys; "
        "print(sys.monitoring.get_tool(sys.monitoring.COVERAGE_ID))'],"
        " capture_output=True, text=True, check=True).stdout\n"
        "    assert out.strip() == 'None', out\n",
        encoding="utf-8",
    )
    assert "12 passed" in _run(plain, "--impacta").stdout


def test_a_test_may_take_away_what_the_recording_stands_on(plain: Path) -> None:
    # attrs checks that it does without sys._getframe, which other Pythons lack.
    (plain / "src/shop/bare.py").write_text(
        "def there(path):\n    return open(path).read()\n", encoding="utf-8"
    )
    (plain / "tests/test_bare.py").write_text(
        "import sys\n\nfrom shop.bare import there\n\n\n"
        "def test_bare(monkeypatch):\n"
        "    monkeypatch.delattr(sys, '_getframe')\n"
        "    assert there('pyproject.toml')\n",
        encoding="utf-8",
    )
    result = _run(plain, "--impacta", "tests/test_bare.py")
    assert "1 passed" in result.stdout, result.stdout + result.stderr
    # What came after it in the test was recorded too.
    _edit(plain / "src/shop/bare.py", "open(path).read()", "open(path).read() + ''")
    result = _run(plain, "--impacta", "tests/test_bare.py")
    assert "1 passed" in result.stdout, result.stdout + result.stderr
