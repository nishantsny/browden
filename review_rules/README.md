# Review rules

Rules a reviewer — human or AI — applies to a browden change. Each rule is a
finding that recurred often enough in review to be worth writing down once,
instead of being rediscovered per pull request.

They exist because the costly mistakes in this repo are not syntax: they are
tests that cannot fail, tests that pay 20 seconds of real Chrome for a pure
function, and tests that assert the fixture rather than the product. A reviewer
reading the diff alone rarely notices those. A reviewer holding this list does.

## How a reviewer uses them

**Read every `review_rules/*/rule.md` once at the start of a review**, then
review the diff with all of them in hand. Once, not per file: they are short,
and a rule only helps if it is in mind before the first hunk is read.

For each rule, `for.md` says which paths it applies to. A rule whose globs match
nothing in the diff is skipped silently — do not report it as passing.

When a rule is broken, say which rule (by folder name), quote the line, and say
which failure from the rule's **Why** section this instance would let through.
A violation with no plausible failure behind it is a style note, not a finding;
report it as such or drop it.

These rules are not exhaustive and they are not a substitute for reading the
code. Nothing here overrides `CONTRIBUTING.md` or the design docs in
`docs/design/`.

## Layout

```
review_rules/
  README.md               this file
  <rule-name>/
    rule.md               what the rule requires, and WHY — the failure it prevents
    examples.md           a good case and a bad case, real repo code wherever possible
    for.md                the files/globs the rule applies to
```

One folder per rule. Exactly those three files — a reviewer loads `rule.md` for
every rule, and reaches for `examples.md` only when a line looks borderline, so
anything longer than a rule and its evidence belongs in `docs/design/` instead.

## Adding a rule

1. **Start from a real finding.** A rule earns its place by having caught
   something: a test that passed while the behaviour was broken, a reviewer
   comment made twice on different PRs. Do not add aspirational rules.
2. `mkdir review_rules/<rule-name>/` — a short imperative name, hyphenated,
   naming the requirement rather than the smell (`assert-refusals-positively`,
   not `bad-negative-asserts`).
3. Write `rule.md`: what the rule requires in one or two sentences, then a
   **Why** section naming the concrete failure it prevents, then how to comply.
   The Why is the part a reviewer quotes, so it must describe a failure, not a
   preference.
4. Write `examples.md`: one **Bad** and one **Good**, each a real snippet from
   this repo with its file path, clearly labelled. Invent code only if the repo
   genuinely has no instance — and if it has none, reconsider step 1.
5. Write `for.md`: the globs, and any explicit exclusions.
6. Add the rule to the table below.

## The rules

| Rule | Requires |
| --- | --- |
| [`e2e-must-load-a-page`](./e2e-must-load-a-page/rule.md) | An e2e test's assertion path must depend on a page that really loaded |
| [`assert-refusals-positively`](./assert-refusals-positively/rule.md) | A refusal is asserted by its own phrase, never as `"x" not in msg` |
| [`assert-browdens-behaviour-not-the-fixtures`](./assert-browdens-behaviour-not-the-fixtures/rule.md) | Assertions must be able to fail from a browden change |
| [`no-unconditional-sleeps`](./no-unconditional-sleeps/rule.md) | Tighten the interval and poll to a deadline; never sleep a fixed wait |
| [`offline-and-deterministic-tests`](./offline-and-deterministic-tests/rule.md) | No test reaches the real network |
| [`parametrize-near-twin-tests`](./parametrize-near-twin-tests/rule.md) | Extend an existing e2e test when it can carry the case; twins differing only in a value are one parametrized test |
| [`fake-only-external-boundaries`](./fake-only-external-boundaries/rule.md) | Fake the driver, network and clock — never private methods or module state |
