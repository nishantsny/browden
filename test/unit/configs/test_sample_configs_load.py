"""Every shipped sample config loads through the real loader and schema.

Regression guard for a whole class of bug: a write action gains a new page-rule
field (e.g. ``field_ids`` for write-text, ``keys`` for press-key) that the
*runtime* parser accepts but the *file-load schema*
(``configs/loader/schema.py``) does not — so the config parses fine in tests that
build ``BrowdenRuntimeConfiguration`` from a dict, yet the deployed server refuses
it on load (``unknown keys [...]``) and the feature is dead in production.

``load_runtime_configuration`` is the one path the live server's ``main()`` takes
on startup, and it raises ``ConfigError`` on a schema-rejected file — so calling
it on each sample here is the same check, without a server or a browser.

Deliberately parametrized over ALL of ``configs/samples/*.yaml`` (not one named
file), so a FUTURE action/field whose sample skips a schema update is caught
automatically — no need to remember to add a per-feature test.
"""
from pathlib import Path

import pytest

from browden.configs.loader import load_runtime_configuration

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "configs" / "samples"
SAMPLES = sorted(SAMPLES_DIR.glob("*.yaml"))


def test_sample_dir_is_populated():
    # Guard the parametrization itself: an empty glob would make the per-sample
    # test below vacuously "pass" (zero cases), hiding a moved/renamed dir.
    assert SAMPLES, f"no sample configs found under {SAMPLES_DIR}"


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda p: p.name)
def test_shipped_sample_loads_under_the_real_schema(sample):
    # Raises ConfigError ("unknown keys ...") if `sample` fails schema validation
    # — the exact production failure this guards against.
    assert load_runtime_configuration(sample) is not None
