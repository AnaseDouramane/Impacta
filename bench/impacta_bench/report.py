"""Write a readable report, with charts, from the benchmark summary."""

from __future__ import annotations

from pathlib import Path
from typing import Any

STRATEGY_LABELS = {
    "impacta": "Impacta",
    "impacta+llm": "Impacta with the model layer",
    "impacta-static": "Impacta, imports only",
    "testmon": "pytest-testmon",
    "picked": "pytest-picked",
    "filename": "Filename match",
    "random": "Random, same size as Impacta",
    "run-all": "Run everything",
}
ORDER = list(STRATEGY_LABELS)
INK, MUTED, ACCENT = "#111111", "#8a8a8a", "#2f6fdf"


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def strategy_table(section: dict[str, Any]) -> str:
    """Markdown table of every strategy in a summary section."""
    rows = [
        "| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) "
        "| Full suite |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    by_name = {s["strategy"]: s for s in section["strategies"]}
    for name in ORDER:
        s = by_name.get(name)
        if s is None:
            continue
        rows.append(
            f"| {STRATEGY_LABELS[name]} | {s['caught']}/{s['mutants']} ({_pct(s['safety'])}) "
            f"| {_pct(s['mean_selection_ratio'])} | {_pct(s['median_selection_ratio'])} "
            f"| {_pct(s['mean_time_ratio'])} | {_pct(s['full_suite_rate'])} |"
        )
    return "\n".join(rows)


def precision_table(section: dict[str, Any]) -> str:
    """How sure the numbers are, and how soon each tool shows the bug."""
    rows = [
        "| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval "
        "| Time to first failure (median) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    by_name = {s["strategy"]: s for s in section["strategies"]}
    for name in ORDER:
        s = by_name.get(name)
        if s is None or name == "impacta+llm":
            continue
        low, high = s.get("miss_rate_ci") or (0.0, 0.0)
        mean_low, mean_high = s.get("mean_selection_ci") or (0.0, 0.0)
        first = s.get("median_first_failure_ratio")
        rows.append(
            f"| {STRATEGY_LABELS[name]} | {s['mutants'] - s['caught']} "
            f"| {_pct(low)} to {_pct(high)} "
            f"| {_pct(s['mean_selection_ratio'])} ({_pct(mean_low)} to {_pct(mean_high)}) "
            f"| {_pct(first) if first is not None else '-'} |"
        )
    return "\n".join(rows)


def group_table(groups: dict[str, dict[str, Any]], label: str) -> str:
    """One row per group: how Impacta and the baselines did on its detected bugs."""
    rows = [
        f"| {label} | Detected bugs | Impacta caught | Impacta tests run (mean / median) "
        "| testmon caught | Random caught | Filename caught |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, section in groups.items():
        by_name = {s["strategy"]: s for s in section["strategies"]}
        impacta = by_name.get("impacta")
        if not section["killed"] or impacta is None:
            continue

        rows.append(
            f"| {name} | {section['killed']} | {_caught(by_name, 'impacta')} "
            f"| {_pct(impacta['mean_selection_ratio'])} / "
            f"{_pct(impacta['median_selection_ratio'])} | {_caught(by_name, 'testmon')} "
            f"| {_caught(by_name, 'random')} "
            f"| {_caught(by_name, 'filename')} |"
        )
    return "\n".join(rows)


TOOLS = ("impacta", "testmon", "picked")


def tools_table(repos: dict[str, dict[str, Any]]) -> str:
    """Impacta and the other tools side by side, one row per repository."""
    labels = " | ".join(f"{STRATEGY_LABELS[t].split(' (')[0]} caught | tests run" for t in TOOLS)
    rows = [f"| Repository | {labels} |", "| --- |" + " ---: | ---: |" * len(TOOLS)]
    for name, section in sorted(repos.items()):
        by_name = {s["strategy"]: s for s in section["strategies"]}
        if not section["killed"] or not all(t in by_name for t in TOOLS):
            continue
        cells = " | ".join(_tool_cells(by_name[t]) for t in TOOLS)
        rows.append(f"| {name} | {cells} |")
    return "\n".join(rows)


def _tool_cells(s: dict[str, Any]) -> str:
    if s.get("errors", 0) == s["mutants"]:
        return "could not run | -"
    return f"{s['caught']}/{s['mutants']} | {_pct(s['mean_selection_ratio'])}"


def _caught(by_name: dict[str, dict[str, Any]], strategy: str) -> str:
    s = by_name.get(strategy)
    return f"{s['caught']}/{s['mutants']}" if s else "-"


def miss_section(misses: list[tuple[str, int]]) -> list[str]:
    """Markdown explaining Impacta's misses by cause."""
    from impacta_bench.misses import CATEGORIES

    if not misses:
        return ["Impacta missed no injected bug that the full suite detects.", ""]
    lines = ["| Why the killing test was not selected | Misses |", "| --- | ---: |"]
    lines += [f"| {CATEGORIES.get(name, name)} | {count} |" for name, count in misses]
    return [*lines, ""]


def _conditions_note(summary: dict[str, Any]) -> list[str]:
    notes = []
    if "tests" in (summary.get("scopes") or []):
        notes.append(
            "**Bugs in test code.** The mutants are in test code outside the tests: fixtures,"
            " helpers, `conftest.py`, setup methods; some delete a statement outright."
        )
    ages = [age for age in summary.get("map_ages") or [] if age]
    if ages:
        notes.append(
            f"**Older maps.** The coverage map was recorded {', '.join(map(str, ages))}"
            " commits before the base, as when a map has not been rebuilt for a while."
        )
    return [line for note in notes for line in (note, "")]


def _set_note(which: str | None) -> list[str]:
    if which == "held-out":
        return [
            "**Held-out repositories.** None of these projects was looked at while Impacta",
            "was developed, and the code was frozen before this run: these numbers are the",
            "estimate for projects Impacta has not seen.",
            "",
        ]
    if which == "development":
        return [
            "**Development set.** Impacta's rules were improved by studying misses on these",
            "projects, so these numbers are optimistic; see the held-out results.",
            "",
        ]
    return []


def render_markdown(
    summary: dict[str, Any], charts: list[str], misses: list[tuple[str, int]] | None = None
) -> str:
    overall = summary["overall"]
    lines = [
        "# Impacta benchmark results",
        "",
        f"Generated {summary['generated_at']} with Impacta {summary['impacta_version']} "
        f"on Python {summary['python']}"
        + (f", code at `{summary['impacta_commit'][:12]}`" if summary.get("impacta_commit") else "")
        + ".",
        "",
        *_set_note(summary.get("set")),
        *_conditions_note(summary),
        f"{overall['commits']} real commits from {len(summary['repos'])} repositories, "
        f"{overall['mutants']} injected bugs, {overall['killed']} of which the full test suite "
        f"detects ({overall['survived']} survived, {overall['timeout']} timed out). Only the "
        "detected bugs count: a selection cannot miss a bug no test catches.",
        "",
        "## All repositories",
        "",
        strategy_table(overall),
        "",
    ]
    for chart in charts:
        lines += [f"![{Path(chart).stem}]({chart})", ""]
    if any("miss_rate_ci" in s for s in overall["strategies"]):
        lines += [
            "## How sure these numbers are",
            "",
            "The miss rate interval is a Wilson 95% interval: with no misses, its upper end",
            "is the highest miss rate still consistent with the data. The tests run interval",
            "resamples whole commits, since bugs on one commit share a coverage map. Time to",
            "first failure is the testing time until a failing test has run, as a share of",
            "the full suite's time, in the order each strategy runs its tests.",
            "",
            precision_table(overall),
            "",
        ]
    if len(summary.get("origins") or {}) > 1:
        lines += [
            "## Injected bugs and real ones",
            "",
            "A real fix undone puts a fix commit's source files back as they were before it,",
            "keeping the tests the fix added: the bug someone actually wrote, and a test",
            "written to catch it. Its size is the fix's, not one line.",
            "",
            group_table(summary["origins"], "Bug"),
            "",
        ]
    by_name = {s["strategy"] for s in overall["strategies"]}
    if all(t in by_name for t in TOOLS):
        lines += [
            "## Compared with other tools",
            "",
            "pytest-testmon selects the tests whose recorded code changed, from a database",
            "built at the commit's parent like Impacta's map. pytest-picked runs the test",
            "files changed since the parent. Tests run is the mean share of the suite.",
            "*Could not run* means the tool failed with an error of its own on every",
            "commit of that repository; its misses there count against it in the totals.",
            "",
            tools_table(summary["repos"]),
            "",
        ]
    if summary.get("kinds"):
        lines += [
            "## Libraries and applications",
            "",
            "Libraries are imported by other code; applications are programs people run,",
            "with their own state (a database, files, a command line).",
            "",
            group_table(summary["kinds"], "Kind"),
            "",
        ]
    if summary.get("sizes"):
        lines += [
            "## Single-line and multi-line changes",
            "",
            "A multi-line mutant combines several single-line ones on different lines,",
            "in different files where the commit allows.",
            "",
            group_table(summary["sizes"], "Mutant"),
            "",
        ]
    if misses is not None:
        lines += ["## Why Impacta missed", "", *miss_section(misses)]
    lines += ["## Per repository", ""]
    for name, section in summary["repos"].items():
        lines += [
            f"### {name}",
            "",
            f"{section.get('kind', 'library').capitalize()}, pinned at "
            f"`{(section.get('ref') or '')[:12]}`; {section['commits']} commits, "
            f"{section['mutants']} mutants ({section['killed']} detected by the suite), "
            f"about {section['suite_tests']} tests.",
            "",
        ]
        if section["killed"]:
            lines += [strategy_table(section), ""]
        else:
            lines += ["No usable mutants: the sampled commits changed no testable logic.", ""]
    return "\n".join(lines)


def render_charts(summary: dict[str, Any], out_dir: Path) -> list[str]:
    """Draw the charts as PNG files and return their names."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "font.size": 10,
            "axes.edgecolor": MUTED,
            "axes.labelcolor": INK,
            "xtick.color": INK,
            "ytick.color": INK,
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    )
    charts = []
    by_name = {s["strategy"]: s for s in summary["overall"]["strategies"]}
    names = [n for n in ORDER if n in by_name]
    if names:
        fig, ax = plt.subplots(figsize=(6.4, 4.2))
        # Strategies that land on the same point share one label.
        points: dict[tuple[float, float], list[str]] = {}
        for name in names:
            s = by_name[name]
            key = (round(s["mean_selection_ratio"] * 100, 1), round(s["safety"] * 100, 1))
            points.setdefault(key, []).append(name)
        # Labels of points on the right stack downwards, so neighbours do not overlap.
        right_points = sorted((p for p in points if p[0] > 70), key=lambda p: (-p[1], p[0]))
        # Near the top only the leftmost point is labelled above, where a long label has
        # room; the others take theirs below on the left.
        top = sorted((p for p in points if p[0] <= 70 and p[1] > 90), key=lambda p: p[0])
        on_left = set(top[1:])
        for (x, y), group in points.items():
            colour = ACCENT if "impacta" in group else INK if "run-all" in group else MUTED
            ax.scatter([x], [y], s=60, color=colour, zorder=3)
            right_side = x > 70 or (x, y) in on_left
            above = not right_side and y > 90  # keeps clear of labels along the top edge
            drop = 14 * right_points.index((x, y)) if (x, y) in right_points else 0
            ax.annotate(
                "\n".join(STRATEGY_LABELS[n] for n in group),
                (x, y),
                xytext=(-8, -4 - drop) if right_side else (8, 6) if above else (8, -4),
                textcoords="offset points",
                ha="right" if right_side else "left",
                va="bottom" if above else "top",
                color=colour,
                fontsize=9,
            )
        ax.set_xlim(0, 110)
        ax.set_ylim(0, 112)
        ax.set_xlabel("Tests run per change (% of suite, mean)")
        ax.set_ylabel("Injected bugs caught (%)")
        ax.set_title("Fewer tests, same safety: the top-left corner is best", loc="left")
        ax.grid(color="#e6e6e6", zorder=0)
        fig.tight_layout()
        name = "tradeoff.png"
        fig.savefig(out_dir / name, dpi=160)
        plt.close(fig)
        charts.append(name)
    return charts


def write_report(summary: dict[str, Any], results_dir: Path) -> Path:
    from impacta_bench.misses import miss_table
    from impacta_bench.summary import load_results

    records = [r for rs in load_results(results_dir).values() for r in rs]
    charts = render_charts(summary, results_dir)
    path = results_dir / "REPORT.md"
    path.write_text(render_markdown(summary, charts, miss_table(records)), encoding="utf-8")
    return path
