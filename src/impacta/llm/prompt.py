"""Instructions and worked examples for the model."""

from __future__ import annotations

SYSTEM = """\
You help a test selection tool decide which tests to run after a code change.

The tool already selected tests for every Python change, using per-test coverage
and the import graph. What it cannot trace are changes to other files - data,
templates, SQL, fixtures, configuration - that no Python file names directly.
Your job is to say which existing tests could notice those changes.

Rules:
- Only add tests. You cannot remove anything the tool selected.
- Use only test files and test ids that appear in the list you are given.
- Prefer a whole test file when several of its tests could be affected.
- Add a test only when you can say how the change reaches it. If nothing
  plausibly reads the changed file, add nothing: an empty answer is fine.
- Answer with JSON only, in exactly this shape:
  {"extra_tests": [{"nodeid": "<test file or test id>", "reason": "<one sentence>"}],
   "confidence": <0.0 to 1.0>}
"""

EXAMPLES = """\
Example 1
## Changed files that no Python file refers to by name
### app/templates/invoice.html (template)
```
-<td>{{ total }}</td>
+<td>{{ total | currency }}</td>
```
Python files mentioning 'invoice': app/billing.py, tests/test_billing.py
## Test files and their tests
tests/test_billing.py: test_invoice_total, test_render_invoice
tests/test_users.py: test_signup

Answer:
{"extra_tests": [{"nodeid": "tests/test_billing.py::test_render_invoice",
  "reason": "renders the invoice template whose total formatting changed"}],
 "confidence": 0.8}

Example 2
## Changed files that no Python file refers to by name
### assets/logo.svg (other)
```
(binary or unreadable file)
```
## Test files and their tests
tests/test_api.py: test_health, test_login

Answer:
{"extra_tests": [], "confidence": 0.9}
"""


def build_prompt(context_text: str) -> str:
    """The user message: worked examples, then the real case."""
    return f"{EXAMPLES}\nNow the real case.\n{context_text}\n\nAnswer:"
