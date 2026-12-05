# Development guide

How to make a change in this repo. [`CONTRIBUTING.md`](./CONTRIBUTING.md) covers
the social side — issues, scope, licensing, releases. This covers the mechanics.

Requires **Python ≥ 3.11** and **Google Chrome** on the host.

```bash
uv sync --extra dev
uv run --extra dev pytest test/unit/     # fast; never launches a browser
uv run --extra dev ruff check .
```

Both commands need the `uv run --extra dev` prefix: the bare `pytest` and `ruff`
binaries are not on `PATH`.

## The loop

1. **Branch off `main`** — in a worktree, see [below](#worktree-lifecycle).
2. **Write the change,** matching the style, naming and comment density around
   it. browden annotates types everywhere and prefers required fields over
   optional-with-`None`.
3. **Write or update tests.** New behaviour needs a unit test at minimum.
   Anything on the browser path needs e2e coverage — but read
   [the review rules](#run-the-review-rules-once) before deciding it needs an
   *e2e* test, because most gate decisions do not.
4. **Add a `CHANGELOG.md` entry under `## [Unreleased]`.** Every PR, including
   refactors, renames and changes to the deploy scripts. Not only user-visible
   ones.
5. **Run the review rules once** over your own diff — see below.
6. **Run the tests.** `test/unit/` always; `test/e2e/` (or the files you
   touched) if you went near the browser path.
   `uv run --extra dev ruff check .` must be clean.
7. **Open a PR against `main`.** CI runs the unit suite on Linux/macOS/Windows
   and the e2e suite on headless Chrome; both must pass.
8. **When the PR is merged, delete the worktree.**

## Run the review rules once

[`review_rules/`](./review_rules/README.md) holds the findings that recurred
often enough in review to be worth writing down: tests that cannot fail, tests
that pay twenty seconds of real Chrome for a pure function, tests that assert
the fixture rather than the product.

**Read every `review_rules/*/rule.md` once, before you read the first hunk of
your diff.** Once per change, not once per file — they are short, and a rule
only helps if it is already in mind. Then read your diff with all of them in
hand.

Each rule's `for.md` says which paths it applies to and lists what to look for
in a diff. A rule whose globs match nothing in your change is skipped silently.

The rules are not a lint pass and nothing enforces them in CI; they are the
questions a reviewer would otherwise have to rediscover. If your change breaks
one and you think the rule is wrong for this case, say so in the PR rather than
leaving the reviewer to find it.

If you hit a problem a rule would have caught but none covers, add it —
`review_rules/README.md` has the steps. A rule earns its place by having caught
something real, so do not add aspirational ones.

## Tests: which layer

The dividing line is mechanical: **if a test's assertion path never loads a
page, it is not an e2e test** (`review_rules/e2e-must-load-a-page`).

- **`test/unit/`** — verdicts and envelopes. A gate decision is a pure function
  of `(rules, url, node)`, so it belongs here: `test/unit/mcp/validator/`
  against real rules, or `test/unit/mcp/gated_fakes.py` at the tool layer
  (canned URL, real gate, real rules). Never launches a browser; runs on
  Linux/macOS/Windows.
- **`test/e2e/`** — only what real Chrome can establish: live visibility and
  layout, real origin and frame boundaries, ChromeDriver's own error wording,
  Chrome's last-window guard, real cookie jars, real process argv, real PNG
  pixels. Keep **one** end-to-end smoke per wiring path (YAML → loader → policy
  → server → browser) rather than one per verdict. The smoke proves the chain;
  the unit tests prove the table.

Tests may fake only **external boundaries** — the driver and its WebElements,
the network, the clock, a `tmp_path` config root, subprocesses. Never stub a
private method or reload a module to swap its globals
(`review_rules/fake-only-external-boundaries`); a stubbed `_helper` once hid a
method that had been deleted and 14 CI failures followed.

Two e2e specifics worth knowing before you spend an afternoon on them:

- **Do not set `TMPDIR` for the e2e suite** — Chrome exits with status 21. Let
  pytest use its default.
- On a machine with no display, `BROWDEN_HEADLESS=1 uv run --extra dev pytest test/e2e/`.

The e2e suite is minutes of real Chrome, and it gates every push. While
iterating, run the files you touched. See
[`docs/measuring-e2e-runtime.md`](./docs/measuring-e2e-runtime.md) before
quoting a runtime figure, and
[ADR](./docs/e2e-test-reconciliation-and-review-rules.md) for why
the suite is shaped the way it is.

## Worktree lifecycle

Work in a **git worktree**, one per change, so `main` stays free and several
changes can be in flight without stashing. The stash stack is shared between
worktrees, so prefer a temporary WIP commit to `git stash` anyway.

```bash
# from the main checkout
git fetch origin main
git worktree add -b my-change ../browden-my-change origin/main
cd ../browden-my-change
uv sync --extra dev
```

A worktree has its own working directory but shares the repository's object
store and refs with the main checkout, so this is cheap — it is not a second
clone.

**Delete the worktree once its PR is merged.** Worktrees are the kind of thing
that accumulates silently: each one keeps a branch ref alive and a full working
tree on disk, and after a few months a checkout is carrying directories for
changes that shipped long ago, which makes it genuinely hard to tell which tree
is the real one.

```bash
cd <main checkout>
git worktree remove ../browden-my-change     # refuses if the tree is dirty
git branch -d my-change                      # the local branch, now merged
git worktree prune                           # tidy stale admin entries
git worktree list                            # check what is left
```

`git worktree remove` refuses to delete a worktree with uncommitted changes,
which is the behaviour you want — if it refuses, look at what is in there before
reaching for `--force`.

Do not delete a worktree you did not create, and do not delete one whose PR is
still open: a reviewer may ask for a change, and the branch is easier to return
to in a tree that still exists.

## Documentation

- A doc about this repo goes **in this repo**, not in a personal notes store.
- Design and decision docs live in [`docs/`](./docs/), named for their subject
  rather than numbered; the older ones sit in [`docs/design/`](./docs/design/).
  A decision record and a design doc are the same artefact here — see
  `docs/design/page-load-timeout.md`, which records a decision — so there is no
  separate ADR directory to keep in step.
- `test/e2e/README.md` and `test/unit/` docstrings are part of the contract —
  if you change what a suite guarantees, change the claim too. The README once
  promised every test was offline while one of them downloaded a file on every
  run (`review_rules/offline-and-deterministic-tests`).
