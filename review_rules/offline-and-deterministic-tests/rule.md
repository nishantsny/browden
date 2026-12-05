# No test reaches the real network

`test/e2e/README.md` states that every test is offline and deterministic. That
is a promise the suite must keep: no test may resolve a public hostname, fetch a
remote file, or depend on a third party being up.

Where a test needs remote data, the data is **pre-seeded** or served from a
local `http.server`, and the test asserts the skip/seeded branch.

## Why

**A test that fetches turns an outage into a red build.**
`test/e2e/test_setup_script.py` pre-seeded the Tranco snapshot but not the
public suffix list, so running setup downloaded
`https://publicsuffix.org/list/public_suffix_list.dat` for real and the test
asserted its 64-hex checksum. That test hard-failed with no network and would
hard-fail during any publicsuffix.org outage -- in a suite whose README promised
the opposite, and whose other tests are carefully offline. A stated guarantee
nobody enforces is worse than no guarantee, because it stops reviewers looking.

The determinism half matters just as much: a test that depends on a remote
file's *contents* changes behaviour when that file changes, so a green run
yesterday says nothing about the code today.

The usual trick for an offline test is a hostname that cannot resolve
(`website-reload-xyz.com`, `blocked-xyz.test`). Note what that costs: the
navigation fails at DNS, so "was not refused" becomes unfalsifiable -- see
`assert-refusals-positively`, which turns that DNS error into the positive
signal instead.

## How to comply

- Pre-seed the snapshot into the config dir before running the code under test,
  and assert it was left alone and the fetch announced itself as skipped. The
  PSL is available on disk from the installed `publicsuffix2` package.
- Or serve the file from an in-process `http.server` on `127.0.0.1` and point
  the code at it.
- Fake `urlopen` for a pipeline whose subject is the download logic -- and if
  that is all the test does, it belongs in `test/unit/`, not `test/e2e/`.
- Use `.test` / `-xyz.com` style names for hosts that must not resolve, and
  assert on the resulting browser-level error rather than the absence of a
  refusal.
- Never assert a checksum of something fetched at test time.
