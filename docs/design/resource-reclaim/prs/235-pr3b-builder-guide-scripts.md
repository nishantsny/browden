# #235 PR 3b: builder scripts for dev setup, checks and e2e runs

**Issue:** #235 (widened scope: scripting the guides) · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Turn the repeated builder command sequences in the guides into scripts, and
make the guides call them (keeping one line per script saying what it runs).

## Scope

**Creates** (`scripts/builder/`, each listed in the builder README):

| Script | What it does |
|---|---|
| `dev-setup.sh` | `uv sync --extra dev`; checks Python ≥ 3.11 and that Chrome is found |
| `check.sh` | `uv run --extra dev ruff check .` then `pytest test/unit/ -q`; `--pr` also fails if `git diff origin/main...HEAD` does not touch `CHANGELOG.md` under `## [Unreleased]` |
| `e2e.sh` | `uv run --extra dev pytest test/e2e/ -q [args]`; sets `BROWDEN_HEADLESS=1` when there is no `DISPLAY`; refuses if `TMPDIR` is set (Chrome exits 21) |
| `e2e-runtime.sh` | refuses if another Chrome/browden is running or `-n` is passed; runs `pytest test/e2e/ -q --durations=25`; prints the pytest total with host, commit, Python, uv and Chrome versions |
| `review-rules.sh` | lists the `review_rules/*/` whose `for.md` globs match the branch diff |

**Rewrites guide text** (details in the design's *Guide by guide*):
- `DEVELOPMENT_GUIDE.md:8-12` (set up + test + lint → `dev-setup.sh`),
  `:31-33` (loop step 6 → `check.sh`; step 4 gains "`check.sh --pr` verifies
  this"), `:45-51` (review rules → `review-rules.sh` output; reading the rules
  stays prose), `:87-89` (headless e2e → `e2e.sh`).
- `CONTRIBUTING.md:19-22` (dev commands), `:45-46` (run unit before pushing).
- `README.md:804-807` (dev commands).
- `docs/measuring-e2e-runtime.md:15-16` (→ `e2e-runtime.sh`; the *why* of each
  rule stays), `:90-92` (→ `check.sh`).
- `test/e2e/README.md:12` (→ `e2e.sh`).

## Tests it adds

See the
[test plan, builder guide scripts](../test-plans/235-dev-env-lifecycle-and-scripts.md#builder-guide-scripts-pr-3b).

- Per-script unit tests for the five scripts.
- `check.sh --pr` fails without a CHANGELOG hunk.

## CHANGELOG `[Unreleased]`

> Added builder scripts for dev setup, checks and e2e runs; the guides now call
> them.

## Depends on / blocks

**Depends on:** [#235 PR 2](235-pr2-scripts-layout-inventory.md).

**Blocks:** nothing in this plan.

Cross-plan: the guide rewrites touch `README.md`/`test/e2e/README.md`, which
#233 (`close_tab` row `:211`, e2e table rows) also edits: different hunks,
expect only rebase-level conflicts. Acceptance specs of #233, #234 and #236 may
merge before this PR creates the wrappers and keep the raw command spelling;
either spelling satisfies their boxes.

## Size

M.

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- The per-script unit tests and the `check.sh --pr` CHANGELOG test pass.
- The five scripts pass `test_every_script_answers_help` and are listed in the
  builder README (`test_every_script_listed_in_its_readme`).
- `test_guides_call_scripts_not_commands` passes for the rewritten guides
  (e.g. `pytest test/e2e/ -q --durations` only next to the script call).
- shellcheck and ruff clean; unit (Linux, macOS, Windows) and headless e2e
  (`BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/ -q` or
  `scripts/builder/e2e.sh`) green; CHANGELOG entry present.
