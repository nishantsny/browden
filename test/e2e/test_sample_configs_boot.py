"""End-to-end: a shipped sample config boots the real MCP server process.

One boot, not twelve. What needs a subprocess here is ``main()``'s *exit
wiring*: a ``ConfigError`` on load becomes a ``parser.error`` and the process
dies before it binds its port, so ``harness.start()`` raises rather than the
server coming up half-configured. That is the only claim in this file a real
process is required for.

Whether each sample *parses* is a pure function of the file -- the
``load_runtime_configuration`` -> ``validate_allowlist_data`` ->
``BrowdenRuntimeConfiguration`` path, with no browser and no socket. All twelve
samples are checked through it, parametrized over the same glob and including
the empty-glob meta-guard, by
``test/unit/configs/test_sample_configs_load.py`` -- in about half a second,
where this file spent twelve server subprocesses and twelve port binds. See
``review_rules/e2e-must-load-a-page``.

The sample booted here is the one the installer actually writes
(``setup/onetime_setup.py``), so this is the configuration a deployed server
really starts under.
"""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLED_SAMPLE = REPO_ROOT / "configs" / "samples" / "read_only_on_popular_websites.yaml"


def test_the_installed_sample_boots_a_real_server(tmp_path):
    from mcp_harness import McpServerHarness

    assert INSTALLED_SAMPLE.exists(), INSTALLED_SAMPLE

    cache = tmp_path / "cache"
    cache.mkdir()  # the harness opens its log file in here, so it must exist
    harness = McpServerHarness(cache, allowlist_path=INSTALLED_SAMPLE)

    # Raises "MCP server died during startup ..." if the sample fails schema
    # validation on load -- the exact production failure this guards against.
    harness.start()
    harness.stop()
