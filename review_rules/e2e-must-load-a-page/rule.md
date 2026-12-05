# An e2e test's assertion path must load a page

A test under `test/e2e/` must have at least one assertion whose outcome depends
on a page that **really loaded in Chrome**. If every assertion would hold with
the browser switched off, the test belongs in `test/unit/`.

The mechanical check: for each assertion, ask *which real-Chrome fact could
change it?* A refusal raised in `validate_url`, `check_action_host` or
`check_element` happens **before** the browser is touched, so the answer for
those is "none" — the gate is a pure function of `(rules, url, node)`.

## Why

Two failures, one cheap and one expensive.

- **The tautological tail.** The shape is a gate refusal followed by "and
  nothing happened" — `_state == "none"`, `assert page_unchanged`,
  `assert "clicked" not in ...`. That second assertion *cannot fail*, because
  the gate refused before anything ran. It reads like end-to-end proof that a
  refusal is inert, and proves nothing. Reviewers trusted this shape across 9
  gating tests, 7 upload refusals and a 12-way config parametrize.
- **The cost.** Each such test pays a real Chrome launch (and often a real MCP
  server subprocess) to reach a function that a unit test reaches in
  milliseconds. The e2e suite gates every deploy, so this is wall-clock on
  every push, forever, for coverage that already exists one layer down.

## How to comply

- Decide what the test is *for*. If it is a verdict (admitted / refused), write
  it in `test/unit/mcp/validator/` against the real rules, or at the tool layer
  against `test/unit/mcp/gated_fakes.py` (canned URL, real gate, real rules).
- Keep it in e2e when the assertion needs something only Chrome produces: a
  real `document.URL` after a load or redirect, computed visibility and layout,
  a real frame or origin boundary, a real tab closing, real PNG pixels, a real
  process, or ChromeDriver's own error wording.
- Keep **one** end-to-end smoke per wiring path (YAML → loader → policy →
  server → browser) rather than one per verdict. The smoke proves the chain;
  the unit tests prove the table.
- If a refusal's inertness is genuinely the subject, assert it where the gate
  does *not* refuse first — e.g. an entry in a `display:none` menu, which only
  a live browser can judge.
