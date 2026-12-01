# Agent session with Impacta's MCP server

A copy of the sample shop project, with a coverage map already built.

## Tools offered to the agent

```json
[
  "select_tests",
  "run_impacted_tests",
  "explain_selection",
  "map_status"
]
```

## map_status()

```json
{
  "exists": true,
  "commit": "53b63f2b6706e9b98aec56bd8a74685673ff2416",
  "head": "53b63f2b6706e9b98aec56bd8a74685673ff2416",
  "commits_behind": 0,
  "diverged": false,
  "built_at": "2026-12-01T22:28:39+00:00",
  "tests": 11,
  "files": 9,
  "modified_files": [],
  "missing_files": [],
  "stale_files": [],
  "usable": true,
  "advice": "The map is usable."
}
```

Task: cap discounts at 100%. The agent edits `apply_percentage` in src/shop/discounts.py and slips a zero into the formula.

## select_tests()

```json
{
  "summary": "4 test(s) affected by 1 changed file(s) since HEAD.",
  "full_suite": false,
  "full_suite_reasons": [],
  "tests": [
    {
      "nodeid": "tests/test_discounts.py::test_apply_percentage",
      "reasons": [
        "runs src/shop/discounts.py:5"
      ]
    },
    {
      "nodeid": "tests/test_cart.py::test_total_with_discount",
      "reasons": [
        "runs src/shop/discounts.py:5"
      ]
    },
    {
      "nodeid": "tests/test_checkout.py::test_receipt",
      "reasons": [
        "runs src/shop/discounts.py:5"
      ]
    },
    {
      "nodeid": "tests/test_checkout.py::test_total_with_tax",
      "reasons": [
        "runs src/shop/discounts.py:5"
      ]
    }
  ],
  "truncated": false,
  "changed_files": [
    "src/shop/discounts.py"
  ],
  "untraced_changes": [],
  "strategy": "coverage+static",
  "base": "HEAD"
}
```

## run_impacted_tests()

```json
{
  "summary": "Ran 4 test(s) (4 selected): 2 failed.",
  "exit_code": 1,
  "full_suite": false,
  "ran": 4,
  "passed": 2,
  "failed": 2,
  "skipped": 0,
  "seconds": 0.003,
  "failures": [
    {
      "nodeid": "tests/test_cart.py::test_total_with_discount",
      "message": ">       assert cart.total(discount_percent=20) == 800\nE       assert 980 == 800\nE        +  where 980 = total(discount_percent=20)\nE        +    where total = <shop.cart.Cart object at 0x7f074e5d5fd0>.total\ntests/test_cart.py:15: AssertionError"
    },
    {
      "nodeid": "tests/test_discounts.py::test_apply_percentage",
      "message": ">       assert apply_percentage(1000, 10) == 900\nE       assert 990 == 900\nE        +  where 990 = apply_percentage(1000, 10)\ntests/test_discounts.py:5: AssertionError"
    }
  ]
}
```

The agent reads the failure messages and fixes the slip, keeping the cap.

## run_impacted_tests() after the fix

```json
{
  "summary": "Ran 6 test(s) (3 selected): all passed.",
  "exit_code": 0,
  "full_suite": false,
  "ran": 6,
  "passed": 6,
  "failed": 0,
  "skipped": 0,
  "seconds": 0.002,
  "failures": []
}
```

The second run selects whole test files: the first run changed the file's line numbers, so its coverage is marked stale and Impacta stays at file level for it until the next `impacta map build`. Slower, never unsafe.
