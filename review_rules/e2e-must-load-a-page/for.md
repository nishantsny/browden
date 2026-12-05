# Applies to

- `test/e2e/**/*.py` — every test function added or changed there.

Also applies when a test is **moved into** `test/e2e/` from anywhere else, and
when an existing e2e test gains an assertion.

## Not this rule

- `test/unit/**` — a unit test has no page to load; this rule says nothing
  about it.
- `perf_benchmark/**` — measures wall-clock on purpose.
- Fixtures and harnesses (`test/e2e/conftest.py`, `test/e2e/mcp_harness.py`,
  `test/e2e/gates.py`, `test/e2e/progress.py`, `test/e2e/pages/*`): they make no
  assertions. Judge the tests that use them.
