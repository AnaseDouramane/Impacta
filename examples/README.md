# Examples

Setups to copy into your own project.

| File | What it shows |
| --- | --- |
| [`github-actions/tests.yml`](github-actions/tests.yml) | Selected tests on pull requests, full suite on `main` |
| [`github-actions/nightly.yml`](github-actions/nightly.yml) | Merge queue and a nightly full run that checks what selection would have missed |
| [`github-actions/sharded.yml`](github-actions/sharded.yml) | Selected tests split across four parallel jobs |
| [`pyproject.toml`](pyproject.toml) | The `[tool.impacta]` settings with their defaults explained |
| [`hooks/pre-push`](hooks/pre-push) | A git hook that runs the affected tests before every push |
| [`agent_session.py`](agent_session.py) | A scripted coding agent using the MCP server |

The workflows use `AnaseDouramane/Impacta@v0.1.0`; pin the version you want.
