# #235 PR 5: operator scripts, and maintainer relock / dependency-bump scripts

**Issue:** #235 (widened scope: scripting the guides) · **Design:** [../design/235-dev-env-lifecycle-and-scripts.md](../design/235-dev-env-lifecycle-and-scripts.md) ·
**Test plan:** [../test-plans/235-dev-env-lifecycle-and-scripts.md](../test-plans/235-dev-env-lifecycle-and-scripts.md) ·
**Master plan:** [../README.md](../README.md)

## Goal

Script the operator steps in `README.md` (service control, health, snapshot
refresh, portal diagnosis, config hardening) and the maintainer relock and
dependency-bump steps in `CONTRIBUTING.md`, and make the guides call them.
Operator scripts serve end users on Linux, macOS and Windows, so they are
stdlib Python and reuse `setup/installers.py` (systemd, launchd, Task
Scheduler). `setup/` does not move.

## Scope

**Creates:**

| Script | What it does |
|---|---|
| `scripts/maintainer/relock.sh` | `uv lock`, then `uv lock --check`; prints the `uv.lock` diffstat |
| `scripts/maintainer/bump-deps.sh [pkg…]` | `uv lock --upgrade` or `--upgrade-package`, `check.sh`, diffstat |
| `scripts/operator/service.py {status,start,stop,restart,logs}` | one front over systemd / launchd / Task Scheduler, `--service-name`; `restart` must never be the default subcommand (it closes Chrome for every session on that service) |
| `scripts/operator/health.py` | service active **and** listening on its port **and** the SSE endpoint answers; exit 0/1 |
| `scripts/operator/refresh_snapshots.py` | `setup/fetch_tranco.py` + `setup/fetch_psl.py` (pass-through `--config-dir`, `--top-n`), then `service.py restart` if a service is installed, else says to restart the agent; says it is about to restart and accepts `--no-restart` |
| `scripts/operator/portal_check.py` (Linux) | the `systemctl --user status` and timed `dbus-send` probes; verdict healthy/broken; `--print-config` prints the `portals.conf` sample |
| `scripts/operator/harden_config.py` (POSIX) | `--check` reports what is not root-owned/read-only; `--apply` runs the `chown`/`chmod` under `sudo` (prompts for a password; not wired into setup automatically) |

`release.sh` stage 4 calls `operator/health.py` instead of its inline check.

**Rewrites guide text:**
- `CONTRIBUTING.md:25-27`, `:65-67`, `:90-94` ("run `uv lock` and commit" ×3 →
  `relock.sh`; the bump bullet at `:65-67` → `bump-deps.sh`).
- `README.md:147-152` (portal diagnosis; choosing the backend at `:154-171`
  stays prose), `:507` and `:759-762` (snapshot refresh; the
  `systemctl --user restart` line at `:761` → `service.py`), `:597-601`
  (hardening).
- `setup/onetime_setup.py`'s printed hardening/refresh hints (the `:349` region)
  point at the scripts.

## Tests it adds

See the
[test plan, operator and maintainer scripts](../test-plans/235-dev-env-lifecycle-and-scripts.md#operator-and-maintainer-scripts-pr-5).

- Unit tests per operator script with the service manager faked at the
  subprocess boundary (`systemctl`/`launchctl`/`schtasks` on a fake `PATH`), on
  all three OSes where applicable.
- `health.py` against a local listening socket.

## CHANGELOG `[Unreleased]`

> Added operator scripts for service control, health checks, snapshot refresh,
> portal diagnosis and config hardening, and maintainer scripts for relocking
> and dependency bumps.

## Depends on / blocks

**Depends on:** [#235 PR 4](235-pr4-move-release-script.md).

**Blocks:** nothing in this plan.

Cross-plan: the `README.md` rewrites (`:507` in particular) sit next to
[#236 PR 3](236-pr3-config-launch-trigger.md)'s `README.md:509-560`, and #233 edits the `close_tab` row (`:211`) and
e2e table rows: different hunks, expect only rebase-level conflicts.

## Size

L.

## Done when

From the [test plan](../test-plans/235-dev-env-lifecycle-and-scripts.md):

- The per-operator-script unit tests and the `health.py` socket test pass on
  every OS where applicable.
- All seven scripts pass `test_every_script_answers_help` and are listed in
  their folder READMEs; `test_guides_call_scripts_not_commands` passes for the
  rewritten guides (`uv lock --upgrade`, `fetch_tranco.py` followed by a
  restart, `systemctl --user restart`, `dbus-send`, `chown -R root:root`).
- `scripts/operator/health.py` exits 0 against the live service, and
  `scripts/operator/service.py status` reports it active.
- `python3 setup/onetime_setup.py --help` and `python3 setup/fetch_tranco.py --help`
  still work from the same paths.
- shellcheck and ruff clean; unit (Linux, macOS, Windows) and headless e2e
  green; CHANGELOG entry present.
