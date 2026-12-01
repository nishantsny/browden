"""Load and resolve allowlist config files.

``load_runtime_configuration`` is the one path from a YAML file to the internal
``BrowdenRuntimeConfiguration``: read, parse, schema-validate, convert. The MCP
server's ``main()`` calls it with the resolved path and hands the result to
the tool layer.
"""
import os
from pathlib import Path

import yaml

from ...mcp.validator.runtime_configuration import BrowdenRuntimeConfiguration
from ...mcp.validator.tranco import TRANCO_FILENAME
from .file_signature import FileSignature
from .paths_from import expand_paths_from
from .schema import ConfigError, validate_allowlist_data

# loader/ -> configs/ -> browden/ -> repo root
_REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_ALLOWLIST = _REPO_ROOT / "configs" / "samples" / "read_only_on_popular_websites.yaml"
USER_CONFIG_DIR = Path("~/.browden")


def load_runtime_configuration(path: Path | str, *,
                               imports: dict[Path, FileSignature] | None = None
                               ) -> BrowdenRuntimeConfiguration:
    """Read ``path``, verify it against the schema, and build the allowlist.

    Page rules' ``paths_from`` files are read here too (relative ones against
    ``path``'s directory) and turned into ordinary ``path`` regexes. Pass
    ``imports`` to learn which files those were: each is added, mapped to its
    signature just before it was read, as soon as it is reached — so a load that
    raises still reports the files it got to. The hot-reload poller watches them.
    """
    path = Path(path).expanduser()
    try:
        text = path.read_text()
    except FileNotFoundError:
        raise ConfigError(f"allowlist config not found: {path}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"{path} is not valid YAML: {e}") from None
    validated = validate_allowlist_data(data, source=str(path))
    sections = expand_paths_from(validated, base_dir=path.parent, source=str(path),
                                 imports={} if imports is None else imports)
    # The Tranco snapshot lives next to the allowlist file (setup fetches it there).
    return BrowdenRuntimeConfiguration(sections, tranco_path=path.parent / TRANCO_FILENAME)


def resolve_allowlist_path(explicit: str | None = None) -> Path | None:
    """Pick the allowlist file to load, most specific first.

    Explicit CLI argument > ``BROWDEN_ALLOWLIST`` env var >
    ``~/.browden/allowlist.yaml`` (installed by setup/onetime_setup.py) >
    the repo sample. None if nothing is found.
    """
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("BROWDEN_ALLOWLIST")
    if env:
        return Path(env).expanduser()
    user = (USER_CONFIG_DIR / "allowlist.yaml").expanduser()
    if user.exists():
        return user
    if SAMPLE_ALLOWLIST.exists():
        return SAMPLE_ALLOWLIST
    return None
