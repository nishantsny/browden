"""``paths_from``: a write-action page rule whose pages are listed in a JSON file.

A page rule under ``click`` / ``write-text`` / ``press-key`` / ``upload-file``
normally carries its page selector inline (``path: [<regex>, ...]``). With
``paths_from: <file>`` it names a JSON file holding an array of URLs instead, so
the list can grow (by hand or by a script) without editing the allowlist:

    write-text:
      docs.google.com:
        - paths_from: gdocs.json      # ["https://docs.google.com/document/d/ABC/edit", ...]
          label: '(?i)(find|replace with|comment|reply)'

Each URL becomes the path regex ``^<its path, escaped>(/.*)?$``: the URL's path
is a prefix at segment boundaries, so ``/document/d/ABC/edit`` admits
``/document/d/ABC/edit`` and ``/document/d/ABC/edit/x`` but neither
``/document/d/ABC/view`` nor ``/document/d/ABCD/edit``. Give the URL a shorter
path (``https://docs.google.com/document/d/ABC``) to cover every view of it.
Query and fragment are ignored.

The file is part of the policy. Whatever can write it can widen what the agent
may do, so it belongs with the allowlist (``~/.browden/``) under the same
protection.

The schema (:mod:`.schema`) checks the rule's shape; this module reads the
files, checks every URL, and hands the gates ordinary ``path`` regexes, so
nothing downstream knows ``paths_from`` exists.
"""
import json
import os
import re
from pathlib import Path

from ...common.url import parse_url
from ...mcp.validator.allowlist import WRITE_ACTIONS, _normalize_path
from .file_signature import FileSignature, file_signature
from .schema import ConfigError

# A page list is a policy file an operator maintains, not a data feed: 1 MiB is
# ~10k Google Docs URLs. The cap exists so an oversized or garbage file fails
# as a refused reload (last-good config stays) instead of as a MemoryError the
# poll loop retries every tick.
MAX_IMPORT_BYTES = 1 << 20


def resolve_paths_from(value: str, base_dir: Path) -> Path:
    """Where ``paths_from: value`` points: ``~`` expanded, a relative path taken
    against ``base_dir`` (the directory of the allowlist that names it)."""
    path = Path(value).expanduser()
    path = path if path.is_absolute() else base_dir / path
    # Normalized (lexically — symlinks are deliberately NOT resolved) so that two
    # spellings of one file are one cache and one ``imports`` key. Otherwise
    # ``gdocs.json`` and ``sub/../gdocs.json`` in two rules read the file twice,
    # and an edit landing between the reads leaves one action judging the old
    # list and another the new one for a poll period.
    return Path(os.path.normpath(path))


def _read_url_list(path: Path, where: str, imports: dict[Path, FileSignature]) -> list[str]:
    """Read ``path`` as a JSON array of strings, recording it in ``imports`` first.

    The signature is taken *before* the read, so an edit landing between the two
    shows up as a changed signature on the next poll and is reloaded, rather than
    being recorded as already seen.
    """
    imports[path] = file_signature(path)
    try:
        size = path.stat().st_size
    except OSError as e:
        raise ConfigError(f"{where}: cannot read {path}: {e}") from None
    if size > MAX_IMPORT_BYTES:
        # Without this the read and json.loads are unbounded, so a multi-GB file
        # at this path raises MemoryError — not a ConfigError, so the refresher's
        # poll loop logs it and retries the whole read every tick, forever.
        raise ConfigError(
            f"{where}: {path} is {size} bytes, over the {MAX_IMPORT_BYTES}-byte "
            f"limit for an imported page list")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as e:   # ValueError covers UnicodeDecodeError and a NUL
        raise ConfigError(f"{where}: cannot read {path}: {e}") from None
    try:
        urls = json.loads(text)
    except (ValueError, RecursionError) as e:   # JSONDecodeError is a ValueError
        # RecursionError: nesting deeper than the decoder will follow. Every
        # failure here has to be a ConfigError, the one error the refresher
        # treats as "refuse this reload, keep the last valid config".
        raise ConfigError(f"{where}: {path} is not valid JSON: {e}") from None
    if not isinstance(urls, list):
        raise ConfigError(
            f"{where}: {path} must hold a JSON array of URL strings, got {type(urls).__name__}")
    for i, url in enumerate(urls):
        if not isinstance(url, str):
            raise ConfigError(
                f"{where}: {path}[{i}] must be a URL string, got {type(url).__name__}")
    return urls


def _path_regex(url: str, host: str, where: str) -> str:
    """The path regex one listed URL grants on ``host``.

    ``host`` is the section key, read through the same URL parser so that a key
    and a URL naming the same host compare equal — but exactly: no ``www.``
    stripping and no subdomain match. A list entry for a different host is an
    error rather than silently skipped, because it is a URL the operator
    believes is granted.
    """
    parsed = parse_url(url)
    if parsed is None:
        raise ConfigError(f"{where}: {url!r} is not a URL")
    if parsed.scheme not in ("http", "https"):
        raise ConfigError(f"{where}: {url!r}: scheme must be http or https, got {parsed.scheme!r}")
    key = parse_url(f"https://{host}/")
    # A trailing root dot is dropped on both sides before comparing: "example.com."
    # and "example.com" are the same host, the section key is allowed to carry the
    # dot, and the matcher's shared ``canonical_host`` drops it too — so without
    # this a legal key spelling refused its own documents with an error naming two
    # hosts a reader would call identical.
    if key is None or parsed.host.rstrip(".") != key.host.rstrip("."):
        raise ConfigError(
            f"{where}: {url!r} is on host {parsed.host!r}, not this rule's host {host!r} "
            f"(hosts must match exactly)")
    # The same normalization the matcher applies to the page's path, so the
    # prefix compares like with like; then trailing slashes go, since the
    # regex supplies the segment boundary itself.
    prefix = _normalize_path(parsed.path).rstrip("/")
    if not prefix:
        raise ConfigError(
            f"{where}: {url!r} has no path — it would grant every page on {host!r} "
            f"(write path: ['.*'] if that is meant)")
    return "^" + re.escape(prefix) + "(/.*)?$"


def _expand_rule(rule: dict, host: str, *, base_dir: Path, where: str,
                 imports: dict[Path, FileSignature],
                 cache: dict[Path, list[str]]) -> dict:
    """``rule`` with ``paths_from`` replaced by the ``path`` regexes it lists."""
    file = resolve_paths_from(rule["paths_from"], base_dir)
    if file not in cache:
        cache[file] = _read_url_list(file, f"{where}.paths_from", imports)
    regexes: list[str] = []
    # ``seen`` rather than ``regex not in regexes``: the list membership test is
    # linear, so deduplicating n URLs cost O(n^2). ``maybe_reload`` is called
    # synchronously from the refresher's poll loop, which runs on the server's
    # asyncio loop, so that time is a stall of EVERY browden tool call, and a
    # list a script grows is the advertised use of this feature.
    seen: set[str] = set()
    for i, url in enumerate(cache[file]):
        regex = _path_regex(url, host, f"{where}.paths_from: {file}[{i}]")
        if regex not in seen:
            seen.add(regex)
            regexes.append(regex)
    expanded = {k: v for k, v in rule.items() if k != "paths_from"}
    # An empty list is a valid file: the rule then matches no page.
    expanded["path"] = regexes
    return expanded


def _expand_section(rules: dict, *, base_dir: Path, where: str,
                    imports: dict[Path, FileSignature],
                    cache: dict[Path, list[str]]) -> dict:
    out: dict = {}
    for host, spec in rules.items():
        if isinstance(spec, list):
            spec = [_expand_rule(r, host, base_dir=base_dir, where=f"{where}.{host}[{i}]",
                                 imports=imports, cache=cache)
                    if isinstance(r, dict) and "paths_from" in r else r
                    for i, r in enumerate(spec)]
        out[host] = spec
    return out


def _expand_body(body: dict, *, base_dir: Path, where: str,
                 imports: dict[Path, FileSignature],
                 cache: dict[Path, list[str]]) -> dict:
    return {key: (_expand_section(section, base_dir=base_dir, where=f"{where}{key}",
                                  imports=imports, cache=cache)
                  if key in WRITE_ACTIONS and isinstance(section, dict) else section)
            for key, section in body.items()}


def expand_paths_from(data: dict, *, base_dir: Path, source: str,
                      imports: dict[Path, FileSignature]) -> dict:
    """A copy of schema-validated ``data`` with every ``paths_from`` turned into ``path``.

    Covers the top-level write sections and those inside each ``profiles``
    entry. ``data`` itself is left untouched. Every file referenced is added to
    ``imports`` (path -> its signature just before the read) as it is reached,
    so a load that fails still reports the files it got to — the refresher
    watches those to notice the fix. A file named by several rules is read once,
    so every rule sees the same snapshot of it.
    """
    cache: dict[Path, list[str]] = {}
    out = _expand_body(data, base_dir=base_dir, where=f"{source}: ",
                       imports=imports, cache=cache)
    profiles = out.get("profiles")
    if isinstance(profiles, dict):
        out["profiles"] = {
            profile_dir: (_expand_body(body, base_dir=base_dir,
                                       where=f"{source}: profiles.{profile_dir}.",
                                       imports=imports, cache=cache)
                          if isinstance(body, dict) else body)
            for profile_dir, body in profiles.items()}
    return out
