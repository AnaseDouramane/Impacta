import ast
from pathlib import Path

import pytest

from impacta_bench.mutation import MultiMutant, Mutant, choose, combine, find_mutants

SOURCE = '''\
def check(n: int, items: list[int]) -> bool:
    """Docstring with 1 < 2 in it."""
    if n > 0 and n in items:
        return n * 2 == 10
    return not items
'''


def _by_operator(lines: set[int]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for mutant in find_mutants(SOURCE, "m.py", lines):
        result.setdefault(mutant.operator, []).append(f"{mutant.original} -> {mutant.replacement}")
    return result


def test_finds_mutants_on_requested_lines_only() -> None:
    found = _by_operator({3})
    assert found["compare"] == ["n > 0 -> n <= 0", "n in items -> n not in items"]
    assert found["boolean"] == ["n > 0 and n in items -> n > 0 or n in items"]
    assert found["constant"] == ["0 -> 1"]
    assert "return-none" not in found


def test_return_and_arithmetic_mutants() -> None:
    found = _by_operator({4, 5})
    assert "return n * 2 == 10 -> return None" in found["return-none"]
    assert found["arithmetic"] == ["n * 2 -> n + 2"]
    assert found["drop-not"] == ["not items -> items"]


def test_docstrings_are_not_mutated() -> None:
    assert find_mutants(SOURCE, "m.py", {2}) == []


@pytest.mark.parametrize("mutant", find_mutants(SOURCE, "m.py", {1, 3, 4, 5}), ids=lambda m: m.id)
def test_apply_changes_exactly_one_line(mutant: Mutant) -> None:
    mutated = mutant.apply(SOURCE)
    ast.parse(mutated)
    changed = [
        number
        for number, (a, b) in enumerate(
            zip(SOURCE.splitlines(), mutated.splitlines(), strict=True), 1
        )
        if a != b
    ]
    assert changed == [mutant.line]


def test_apply_handles_non_ascii_lines() -> None:
    source = 'LABEL = "caffè"; LIMIT = 3 > 2\n'
    (mutant,) = [m for m in find_mutants(source, "m.py", {1}) if m.operator == "compare"]
    assert mutant.apply(source) == 'LABEL = "caffè"; LIMIT = 3 <= 2\n'


def test_apply_refuses_mismatched_source() -> None:
    mutant = find_mutants(SOURCE, "m.py", {3})[0]
    with pytest.raises(ValueError, match="expected"):
        mutant.apply(SOURCE.replace("n > 0", "m > 0"))


def test_choose_is_reproducible_and_diverse() -> None:
    mutants = find_mutants(SOURCE, "m.py", {3, 4, 5})
    first = choose(mutants, 3, seed=1)
    assert first == choose(mutants, 3, seed=1)
    assert len({m.line for m in first}) == 3
    assert len(choose(mutants, 100, seed=1)) == len(mutants)


def test_syntax_errors_yield_nothing() -> None:
    assert find_mutants("def broken(:\n", "m.py", {1}) == []


TWO_FILES = {
    "a.py": "def f(x):\n    return x + 1\n\n\ndef g(x):\n    return x > 2\n",
    "b.py": "LIMIT = 3\n\n\ndef h(x):\n    return x * 2\n",
}


def _candidates() -> list[Mutant]:
    return find_mutants(TWO_FILES["a.py"], "a.py", {2, 6}) + find_mutants(
        TWO_FILES["b.py"], "b.py", {1, 5}
    )


def test_combine_spreads_over_lines_and_files() -> None:
    combined = combine(_candidates(), size=3, count=4, seed=1)
    assert len(combined) == 4
    assert len({m.id for m in combined}) == 4
    for mutant in combined:
        assert mutant.size == 3
        assert len({(p.path, p.line) for p in mutant.parts}) == 3
        assert mutant.paths == ("a.py", "b.py")
    assert combine(_candidates(), size=3, count=4, seed=1) == combined


def test_combine_needs_two_distinct_lines() -> None:
    single_line = find_mutants(TWO_FILES["a.py"], "a.py", {2})
    assert combine(single_line, size=3, count=2, seed=0) == []
    assert combine(_candidates(), size=2, count=0, seed=0) == []


def test_multi_mutant_applies_every_part(tmp_path: Path) -> None:
    for name, source in TWO_FILES.items():
        (tmp_path / name).write_text(source, encoding="utf-8")
    (mutant,) = combine(_candidates(), size=4, count=1, seed=3)
    mutant.apply_to(tmp_path)
    changed = set()
    for name, source in TWO_FILES.items():
        mutated = (tmp_path / name).read_text(encoding="utf-8")
        ast.parse(mutated)
        pairs = zip(source.splitlines(), mutated.splitlines(), strict=True)
        for number, (a, b) in enumerate(pairs, 1):
            if a != b:
                changed.add((name, number))
    assert changed == {(p.path, p.line) for p in mutant.parts}
    assert mutant.id.startswith("multi:")


def test_multi_mutant_rejects_parts_on_one_line() -> None:
    first = find_mutants(TWO_FILES["a.py"], "a.py", {2})[0]
    with pytest.raises(ValueError, match="distinct lines"):
        MultiMutant((first, first))
