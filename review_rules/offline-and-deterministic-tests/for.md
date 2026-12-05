# Applies to

- `test/e2e/**/*.py`
- `test/unit/**/*.py`
- `setup/**` tests in particular, since the setup script's job includes
  fetching.

## What to look for in a diff

- a literal `http://` / `https://` URL pointing anywhere but `127.0.0.1` or
  `localhost`
- a call into the fetch/ensure helpers (`ensure_psl`, `fetch_tranco`,
  `urlopen`, `requests.*`) that is neither faked nor pre-seeded
- running `setup/onetime_setup.py` (or any installer path) without seeding
  every snapshot it would otherwise download
- a checksum, byte count or line count asserted against something not committed
  to the repo
- a hostname that looks real (`google.com`, `github.io`) used as a *navigation*
  target rather than as a string fed to a gate

## Not this rule

- Real hostnames used purely as data in a gate decision: a Tranco snapshot
  listing `google.com`, or `validate_url("https://google.com.evil-xyz.test/")`.
  Nothing is resolved.
- Deliberately unresolvable hosts (`*.test`, `*-xyz.com`) as navigation
  targets. That is the intended pattern — but assert the browser-level error
  positively, per `assert-refusals-positively`.
- `127.0.0.1` / `localhost` HTTP servers started by the test itself.
