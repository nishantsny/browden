# Probes

One-off measurements that a design decision rests on. They are kept here so the
facts can be re-checked (after a Chrome upgrade, or a change to the code they
measure) instead of re-derived from scratch. They are not tests: they print
what they observe, and a human compares it with the expected result below and
with the design doc that cites it.

Run them from the repo root with the dev venv. Each uses a fresh temporary
profile and a local HTTP server, and removes both afterwards (`--keep` to
inspect them). They never touch a configured or default profile.

| probe | question | design doc |
|---|---|---|
| `cookie_probe.py` | Does `shutdown()` keep persistent and session cookies across a relaunch? Does `session.restore_on_startup` change that? | `docs/design/resource-reclaim/design/233-session-reclaim.md`, "Cookies across a retirement" |
| `quit_probe.py` | Does `driver.quit()` end an attached Chrome? Does SIGTERM alone flush a just-set cookie? | same section; the reason CDP `Browser.close` is not adopted |

```sh
BROWDEN_HEADLESS=1 .venv/bin/python -I scripts/builder/probes/cookie_probe.py
BROWDEN_HEADLESS=1 .venv/bin/python -I scripts/builder/probes/cookie_probe.py --restore
BROWDEN_HEADLESS=1 .venv/bin/python -I scripts/builder/probes/quit_probe.py
```

## Results on record

2026-12-12, Chrome 159.0.8154.58, `--headless=new`, browden at origin/main 6c6d211.

| step | result |
|---|---|
| `driver.quit()` alone | Chrome keeps running (Selenium is attached over `debuggerAddress`). SIGTERM is what ends Chrome. |
| SIGTERM (`_terminate`) | Clean exit: return code 0 in 0.03–0.12 s (re-run the same day: 0.06–0.12 s), SIGKILL never fires. `profile.exit_type = "SessionEnded"`. |
| `Default/Cookies` after exit | Both `persist` (`is_persistent=1`) and `sess` (`is_persistent=0`), including a cookie set under a second before SIGTERM. |
| relaunch, default prefs | `persist` present, `sess` gone. |
| relaunch with `--restore` | Both present. Headless did not reopen the old tab; headful restore does. |

Not covered: headful Chrome. The deployed service is headful; the plan's live
acceptance check covers that.

## Other measurements in the plan

- **Per-profile leak (#233 repro).** Done against the running service through
  MCP tools, not a script: count the server's open FDs
  (`ls /proc/<server pid>/fd | wc -l`), chromedriver connections and child
  processes; call `new_blank_tab(profile_dir="/tmp/fd-probe")`; count again;
  `close_tab` it; count again. Recorded: 27 / 3 / 6 → 29 / 4 / 8 → unchanged.
  The plan's acceptance spec turns this into the `reclaim-probe` check
  (`pgrep -fc -- '--user-data-dir=/tmp/reclaim-probe'` prints `0`).
- **Server memory and CPU.** `perf_benchmark/mem_profile.py` (already in the
  repo) samples the server process only; see
  `docs/design/resource-reclaim/design/234-perf-benchmark-teardown.md`.

When you add a probe, add a row to both tables and cite it from the design doc.
