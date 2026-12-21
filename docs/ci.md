# Impacta in CI (GitHub Actions)

The action runs only the affected tests on pull requests and the whole suite
everywhere else. The full runs are the safety net, and they also rebuild the
coverage map that the next pull requests use.

## Minimal setup

```yaml
name: Tests

on:
  pull_request:
  push:
    branches: [main]

jobs:
  test:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write   # for the pull request comment
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0       # history to find the pull request's merge base
      - uses: actions/setup-python@v7
        with:
          python-version: "3.13"
      - run: python -m pip install -e . --group dev   # however your project installs
      - uses: AnaseDouramane/Impacta@v0.1.0
```

What happens:

| Event | Mode | What runs |
| --- | --- | --- |
| `pull_request` | selected | Tests affected by the changes since the merge base with the target branch |
| `push`, `merge_group`, `schedule`, `workflow_dispatch` | full | Every test, then the coverage map is saved to the cache |

The step fails when a test fails, like a plain `pytest` step.

## The coverage map cache

The map is cached under the key `impacta-map-<os>-<commit>`. A run restores the newest
map saved before it and Impacta checks that the map's commit belongs to the current
history. If it does not, or if there is no map yet, selection falls back to the import
graph: still correct, at file level instead of line level.

The first pull request after setting this up has no map yet. Run the workflow once on
`main` (a push or a manual run) to seed it.

## Merge queue and nightly runs

Add the events, and the action runs the full suite for them:

```yaml
on:
  pull_request:
  merge_group:
  schedule:
    - cron: "17 3 * * *"
```

Before a full run, Impacta asks what a selected run would have picked. If a test
fails that the selection would have skipped, the job summary says so under
**Selection check**, and the details are kept in `.impacta/misses.json`. This is how
to know, on your own code, whether skipping tests is safe.

## Sharding

Split the tests across parallel jobs, balanced by the durations in the map:

```yaml
jobs:
  test:
    strategy:
      matrix:
        shard: [1, 2, 3, 4]
    steps:
      # ... checkout, Python, install ...
      - uses: AnaseDouramane/Impacta@v0.1.0
        with:
          shard: ${{ matrix.shard }}
          shards: 4
```

Every shard computes the same split from the same cached map, so together they run
each selected test once. Sharded full runs do not refresh the cached map; keep one
unsharded full job (the nightly one, for example) to do that. Pull request comments
are only posted by unsharded runs.

## Inputs and outputs

| Input | Default | Meaning |
| --- | --- | --- |
| `base` | `auto` | Ref to compare against; `auto` is the merge base on pull requests, the previous commit otherwise |
| `mode` | `auto` | `selected`, `full`, or `auto` (by event, as above) |
| `pytest-args` | | Extra pytest arguments; quotes work, variables and wildcards are not expanded |
| `working-directory` | `.` | Where the Python project is |
| `shard`, `shards` | `1`, `1` | This job's shard and the number of shards |
| `comment` | `true` | Post and update a pull request comment |
| `github-token` | `github.token` | Token used for the comment |

Outputs: `mode`, `selected`, `failed`.

## Other CI systems

The action is a thin wrapper around one command, which works anywhere:

```bash
pip install "git+https://github.com/AnaseDouramane/Impacta.git"
impacta ci run --base origin/main --mode selected   # on change requests
impacta ci run --mode full                          # on the main branch, then cache .impacta/
```

`impacta stats` shows how much test time selection has saved so far.
