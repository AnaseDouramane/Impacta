# The model layer

Impacta selects tests from per-test coverage and the import graph. Both only
see Python. A change to a data file, a template, a SQL query or a test fixture
can break tests too, so Impacta handles those changes in three steps.

1. **Classify.** Changed files that are not modules of the project get a kind:
   data, template, SQL, fixture, migration, script, docs or CI. Docs and CI
   changes need no tests.
2. **Trace by name.** If a Python file mentions the changed file's name
   (`"tax_rates.json"`), the tests that reach that file are selected, with the
   reason (`uses shop.config, which reads src/shop/data/tax_rates.json`).
   This step is deterministic and always on.
3. **Ask a model**, only for what is left: changes no Python file names, such as a
   template loaded by a computed name or fixtures read with a glob. This step is
   optional and off by default.

## What the model sees and what it can do

The model gets the diff of each untraced file (60 lines at most), the Python files
that mention the file's stem, the tests already selected, and the list of test files
with their test functions, all within a fixed size budget. It answers with JSON
that must validate against a strict schema.

The model can only **add** tests. Its answer has no way to remove one, and every
test id it gives is checked against the real test files: invented ids are
rejected. A wrong answer therefore costs time, never safety. Any error (no key,
timeout, invalid answer) is reported and the selection goes on without it.

Answers are cached by a hash of the model and the full prompt, so the same change
never costs a second call. Every call is logged with its tokens, latency and cost.

## Setup

```bash
pip install "impacta[llm] @ git+https://github.com/AnaseDouramane/Impacta.git"
export OPENROUTER_API_KEY=...
```

```toml
[tool.impacta.llm]
enabled = true
provider = "openrouter"        # openrouter, openai, groq or anthropic
model = "<model id>"
# api-key-env = "MY_KEY"       # defaults to the provider's usual variable
# base-url = "http://localhost:8000/v1"   # any OpenAI-compatible server
input-cost-per-mtok = 0.15     # optional, in USD, to report cost
output-cost-per-mtok = 0.60
```

`impacta select --no-llm` or `--offline` (or `IMPACTA_OFFLINE=1`) skips the model
for one run; `--llm` turns it on for one run.

## Evaluation

[`bench/llm_eval/cases.json`](https://github.com/AnaseDouramane/Impacta/blob/main/bench/llm_eval/cases.json) holds cases built on the
sample project, each with the tests that really depend on the change. Without a
model, Impacta finds the dependencies that are named and correctly adds nothing for
an unused file:

| Case | Recall without a model |
| --- | ---: |
| data file read by name | 100% |
| template loaded by a computed name | 0% |
| fixtures loaded with a glob | 0% |
| unused asset | 100% |

Score a model on the same cases:

```bash
uv run python bench/run_benchmark.py llm-eval --provider openrouter --model <model id>
```

and compare Impacta with and without it on the commit benchmark:

```bash
uv run python bench/run_benchmark.py run --llm-provider openrouter --llm-model <model id>
```

## Limits

- Four cases are a smoke test, not a benchmark. The commit benchmark rarely
  reaches the model, because its injected bugs are in Python code.
- The model sees test names, not test bodies, to keep prompts small. A test whose
  name says nothing about what it reads is hard to find.
- Name tracing matches file names as plain text. A generic name (`config.yaml`)
  can select more tests than needed; that only costs time.
