"""RuntimeConfigurationRefresher: the live allowlist and its lock-free hot-reload.

The refresher owns the current BrowdenRuntimeConfiguration and swaps in a fresh one (an
atomic attribute rebind — RCU) when the backing file changes. These exercise the
pure decision (maybe_reload) plus the async poller that drives it.
"""
import asyncio
import gzip

import pytest

from browden.configs.loader.refresher import RuntimeConfigurationRefresher, _stat_signature
from browden.mcp.validator.tranco import TRANCO_FILENAME


def _write(path, *, top_n: int) -> None:
    """A minimal valid allowlist whose Tranco top_n we vary so reloads are observable."""
    path.write_text(
        "read:\n"
        f"  tranco: {{enabled: true, top_n: {top_n}}}\n"
        "  website_overrides:\n"
        '    "*": [".*"]\n'
    )


@pytest.fixture
def config(tmp_path):
    f = tmp_path / "allowlist.yaml"
    _write(f, top_n=1000)
    return f


def test_from_path_loads_and_watches(config):
    r = RuntimeConfigurationRefresher.from_path(config)
    assert r.runtime_configuration.access_rules.read_policy.is_allowed("anything.test", "/")  # "*" override admits it


def test_reload_swaps_in_edited_config(config):
    r = RuntimeConfigurationRefresher.from_path(config)
    before = r.runtime_configuration
    # A different-size edit changes the (mtime, size) signature.
    config.write_text(
        "read:\n"
        "  tranco: {enabled: true, top_n: 5}\n"
        "  website_overrides:\n"
        '    "specific.test": ["^/ok"]\n'
    )
    assert r.maybe_reload() is True
    assert r.runtime_configuration is not before                          # atomic swap happened
    assert r.runtime_configuration.access_rules.read_policy.override_has_host("specific.test")
    assert not r.runtime_configuration.access_rules.read_policy.override_has_host("anything.test")  # "*" gone


def test_reload_to_disallowed_wins_over_the_contains_memo(tmp_path):
    """website.com is allowed via Tranco, then the config is tightened so it isn't.

    The first is_allowed populates the old policy's per-instance ``contains``
    memo with True for website.com. After ``maybe_reload()`` the *fresh*
    ``PopularityAllowlist`` must answer for itself: the gate now denies
    website.com — a stale memoized allow must never survive the RCU swap.
    """
    with gzip.open(tmp_path / TRANCO_FILENAME, "wt", encoding="utf-8") as fh:
        fh.write("popular-anchor.com\nwebsite.com\n")
    cfg = tmp_path / "allowlist.yaml"
    cfg.write_text("read:\n  tranco: {enabled: true, top_n: 10}\n")
    r = RuntimeConfigurationRefresher.from_path(cfg)
    assert r.runtime_configuration.access_rules.read_policy.is_allowed("website.com", "/")  # memo holds True
    # Tighten top_n to 1: the snapshot's second line (website.com) falls out.
    cfg.write_text("read:\n  tranco: {enabled: true, top_n: 1}\n# tightened\n")
    assert r.maybe_reload() is True
    assert not r.runtime_configuration.access_rules.read_policy.is_allowed("website.com", "/")
    assert r.runtime_configuration.access_rules.read_policy.is_allowed("popular-anchor.com", "/")  # still listed


def test_unchanged_file_is_a_noop(config):
    r = RuntimeConfigurationRefresher.from_path(config)
    before = r.runtime_configuration
    assert r.maybe_reload() is False  # same signature
    assert r.runtime_configuration is before


def test_static_refresher_watches_nothing(config):
    fixed = RuntimeConfigurationRefresher.from_path(config).runtime_configuration
    r = RuntimeConfigurationRefresher.static(fixed)
    config.write_text("read:\n  enabled: false\n")  # edit ignored: no path watched
    assert r.maybe_reload() is False
    assert r.runtime_configuration is fixed


def test_invalid_edit_keeps_last_good_and_stops_retrying(config):
    r = RuntimeConfigurationRefresher.from_path(config)
    before = r.runtime_configuration
    config.write_text("read: [unclosed\n")  # no longer valid YAML
    assert r.maybe_reload() is False   # fail-safe: not swapped
    assert r.runtime_configuration is before       # last-good retained
    # Signature was recorded, so the same broken file isn't re-parsed next tick.
    assert r._watched == {config: _stat_signature(config)}
    assert r.maybe_reload() is False


def test_deleted_file_keeps_last_good(config):
    r = RuntimeConfigurationRefresher.from_path(config)
    before = r.runtime_configuration
    config.unlink()
    assert r.maybe_reload() is False
    assert r.runtime_configuration is before


def test_stat_signature_none_for_missing(tmp_path):
    assert _stat_signature(tmp_path / "nope.yaml") is None


def test_run_poller_reloads_then_cancels_cleanly(config):
    r = RuntimeConfigurationRefresher.from_path(config, interval=0.01)

    async def _drive() -> None:
        before = r.runtime_configuration
        async with r.run():
            _write(config, top_n=7)  # size differs from the 1000 seed -> new signature
            for _ in range(200):     # give the poller ticks to notice
                await asyncio.sleep(0.01)
                if r.runtime_configuration is not before:
                    break
            assert r.runtime_configuration is not before
        # On exit the poller task is cancelled; no pending tasks leak.
        assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    asyncio.run(_drive())


def test_a_reload_awaits_the_registered_hooks(config):
    """A hook runs after the swap, and sees the configuration the swap installed.

    This is what lets a setting that is only applied when Chrome *starts* be
    acted on at all: by the time the hook runs, the new config is the live one.
    """
    r = RuntimeConfigurationRefresher.from_path(config, interval=0.01)
    seen: list[bool] = []

    async def hook() -> None:
        seen.append(r.runtime_configuration.software_webgl)

    r.on_reload(hook)

    async def _drive() -> None:
        async with r.run():
            config.write_text("infra:\n  software_webgl: true\n")
            for _ in range(200):
                await asyncio.sleep(0.01)
                if seen:
                    break
        assert seen == [True]

    asyncio.run(_drive())


def test_no_reload_runs_no_hook(config):
    """An untouched file is not an event: hooks fire on a *change*, not on a tick."""
    r = RuntimeConfigurationRefresher.from_path(config, interval=0.01)
    calls: list[int] = []

    async def hook() -> None:
        calls.append(1)

    r.on_reload(hook)

    async def _drive() -> None:
        async with r.run():
            for _ in range(20):          # ample ticks, no edit
                await asyncio.sleep(0.01)
        assert calls == []

    asyncio.run(_drive())


def test_a_failing_hook_keeps_the_new_config_and_the_poller(config):
    """The swap is the priority; acting on it is a consequence that may fail.

    A hook that raises must not undo the reload (the gate is already running
    under the new rules) and must not kill the poller, or one bad restart would
    freeze every later edit out of the process.
    """
    r = RuntimeConfigurationRefresher.from_path(config, interval=0.01)
    calls: list[int] = []

    async def hook() -> None:
        calls.append(1)
        raise RuntimeError("could not restart the browser")

    r.on_reload(hook)

    async def _drive() -> None:
        async with r.run():
            config.write_text("infra:\n  software_webgl: true\n")
            for _ in range(200):
                await asyncio.sleep(0.01)
                if calls:
                    break
            assert r.runtime_configuration.software_webgl is True   # swapped anyway

            # ...and the poller is still alive, so the next edit still lands.
            config.write_text("infra:\n  software_webgl: false\n  max_tabs_per_session: 3\n")
            for _ in range(200):
                await asyncio.sleep(0.01)
                if r.runtime_configuration.max_tabs_per_session == 3:
                    break
            assert r.runtime_configuration.max_tabs_per_session == 3
            assert len(calls) == 2

    asyncio.run(_drive())


def test_static_run_is_a_harmless_noop(config):
    r = RuntimeConfigurationRefresher.static(RuntimeConfigurationRefresher.from_path(config).runtime_configuration)

    async def _drive() -> None:
        async with r.run():           # no file watched: yields, poller finishes at once
            await asyncio.sleep(0.01)

    asyncio.run(_drive())
