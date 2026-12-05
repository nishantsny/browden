"""``paths_from``: a write-action page rule whose pages are listed in a JSON file.

Real files under tmp_path throughout: the loader reads them, the refresher stats
them, and nothing is faked.
"""
import json
import os
from pathlib import Path

import pytest

from browden.configs.loader import ConfigError, load_runtime_configuration
from browden.configs.loader.refresher import RuntimeConfigurationRefresher
from browden.mcp.validator import BrowdenRuntimeConfiguration

HOST = "docs.google.com"
DOC = "https://docs.google.com/document/d/ABC/edit?tab=t.x#heading=h.1"


def _allowlist(tmp_path: Path, paths_from: str = "gdocs.json", *, extra: str = "",
               action: str = "write-text") -> Path:
    f = tmp_path / "allowlist.yaml"
    f.write_text(
        f"{action}:\n"
        f"  {HOST}:\n"
        f"    - paths_from: {paths_from}\n"
        f"      label: '.*'\n"
        f"{extra}"
    )
    return f


def _urls(path: Path, urls: object) -> Path:
    path.write_text(json.dumps(urls))
    return path


def _patterns(rc: BrowdenRuntimeConfiguration, path: str, action: str = "write-text") -> list[str]:
    """The regexes of the rules that govern ``path``."""
    return [p.pattern for r in rc.access_rules.rules_for(action, HOST, path) for p in r.patterns]


def _granted(rc: BrowdenRuntimeConfiguration, path: str, action: str = "write-text") -> bool:
    return bool(rc.access_rules.rules_for(action, HOST, path))


# -- what a file grants -------------------------------------------------------------


def test_each_url_becomes_a_segment_bounded_path_prefix(tmp_path):
    _urls(tmp_path / "gdocs.json", [DOC])
    rc = load_runtime_configuration(_allowlist(tmp_path))
    assert _patterns(rc, "/document/d/ABC/edit") == [r"^/document/d/ABC/edit(/.*)?$"]
    assert _granted(rc, "/document/d/ABC/edit")
    assert _granted(rc, "/document/d/ABC/edit/x")
    assert not _granted(rc, "/document/d/ABCD/edit")
    assert not _granted(rc, "/document/d/ABC/view")
    assert not _granted(rc, "/document/d/ABC")


def test_a_shorter_url_covers_every_view_of_the_document(tmp_path):
    _urls(tmp_path / "gdocs.json", ["https://docs.google.com/document/d/ABC/"])
    rc = load_runtime_configuration(_allowlist(tmp_path))
    assert _patterns(rc, "/document/d/ABC") == [r"^/document/d/ABC(/.*)?$"]   # trailing slash stripped
    for path in ("/document/d/ABC", "/document/d/ABC/edit", "/document/d/ABC/view"):
        assert _granted(rc, path)
    assert not _granted(rc, "/document/d/ABCD/edit")


@pytest.mark.parametrize("action", ["click", "write-text", "press-key"])
def test_every_write_section_takes_it(tmp_path, action):
    _urls(tmp_path / "gdocs.json", [DOC])
    extra = "      keys: ['Enter']\n" if action == "press-key" else ""
    rc = load_runtime_configuration(_allowlist(tmp_path, action=action, extra=extra))
    assert _granted(rc, "/document/d/ABC/edit", action)
    assert not _granted(rc, "/document/d/OTHER/edit", action)


def test_inside_a_profile(tmp_path):
    _urls(tmp_path / "gdocs.json", [DOC])
    profile = str(tmp_path / "profile")   # absolute on every OS, as a profile key must be
    f = tmp_path / "allowlist.yaml"
    f.write_text(
        "profiles:\n"
        f"  '{profile}':\n"
        "    write-text:\n"
        f"      {HOST}:\n"
        "        - paths_from: gdocs.json\n"
        "          label: '.*'\n")
    rules = load_runtime_configuration(f).access_rules_for(profile)
    assert rules.rules_for("write-text", HOST, "/document/d/ABC/edit")
    assert not rules.rules_for("write-text", HOST, "/document/d/OTHER/edit")


def test_duplicates_are_deduplicated(tmp_path):
    _urls(tmp_path / "gdocs.json", [DOC, "https://docs.google.com/document/d/ABC/edit/",
                                    "http://DOCS.google.com/document/d/ABC/edit"])
    rc = load_runtime_configuration(_allowlist(tmp_path))
    assert _patterns(rc, "/document/d/ABC/edit") == [r"^/document/d/ABC/edit(/.*)?$"]


def test_an_empty_list_matches_nothing(tmp_path):
    _urls(tmp_path / "gdocs.json", [])
    rc = load_runtime_configuration(_allowlist(tmp_path))
    assert not _granted(rc, "/document/d/ABC/edit")
    assert not _granted(rc, "/")


def test_regex_metacharacters_in_a_path_are_literal(tmp_path):
    _urls(tmp_path / "gdocs.json", ["https://docs.google.com/a.b+c"])
    rc = load_runtime_configuration(_allowlist(tmp_path))
    assert _granted(rc, "/a.b+c")
    assert not _granted(rc, "/aXb+c")


# -- where the file is found ------------------------------------------------------


def test_a_relative_path_resolves_against_the_allowlist_directory(tmp_path, monkeypatch):
    conf = tmp_path / "conf"
    (conf / "lists").mkdir(parents=True)
    _urls(conf / "lists" / "gdocs.json", [DOC])
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)   # the process's cwd must not matter
    rc = load_runtime_configuration(_allowlist(conf, "lists/gdocs.json"))
    assert _granted(rc, "/document/d/ABC/edit")


def test_an_absolute_path_is_used_as_is(tmp_path):
    lists = tmp_path / "lists"
    lists.mkdir()
    _urls(lists / "gdocs.json", [DOC])
    conf = tmp_path / "conf"
    conf.mkdir()
    rc = load_runtime_configuration(_allowlist(conf, f"'{lists / 'gdocs.json'}'"))
    assert _granted(rc, "/document/d/ABC/edit")


def test_tilde_expands_to_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))   # what expanduser reads on Windows
    _urls(tmp_path / "gdocs.json", [DOC])
    conf = tmp_path / "conf"
    conf.mkdir()
    rc = load_runtime_configuration(_allowlist(conf, "~/gdocs.json"))
    assert _granted(rc, "/document/d/ABC/edit")


def test_imports_reports_the_files_read(tmp_path):
    json_file = _urls(tmp_path / "gdocs.json", [DOC])
    imports: dict = {}
    load_runtime_configuration(_allowlist(tmp_path), imports=imports)
    assert list(imports) == [json_file]


def test_imports_reports_a_file_even_when_the_load_fails(tmp_path):
    imports: dict = {}
    with pytest.raises(ConfigError):
        load_runtime_configuration(_allowlist(tmp_path), imports=imports)  # gdocs.json missing
    assert imports == {tmp_path / "gdocs.json": None}


# -- refused at load --------------------------------------------------------------


@pytest.mark.parametrize("content, message", [
    ("[not json", "not valid JSON"),
    ('{"urls": []}', "JSON array"),
    ('"https://docs.google.com/document/d/ABC"', "JSON array"),
    ('["https://docs.google.com/document/d/ABC", 7]', "must be a URL string"),
])
def test_a_malformed_file_is_refused(tmp_path, content, message):
    (tmp_path / "gdocs.json").write_text(content)
    with pytest.raises(ConfigError, match=message):
        load_runtime_configuration(_allowlist(tmp_path))


def test_a_missing_file_is_refused(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load_runtime_configuration(_allowlist(tmp_path))


@pytest.mark.parametrize("url", [
    "https://www.docs.google.com/document/d/ABC",   # www. is a different host here
    "https://sub.docs.google.com/document/d/ABC",
    "https://google.com/document/d/ABC",
    "https://evil.example/document/d/ABC",
])
def test_a_url_on_another_host_is_refused(tmp_path, url):
    _urls(tmp_path / "gdocs.json", [url])
    with pytest.raises(ConfigError, match="not this rule's host"):
        load_runtime_configuration(_allowlist(tmp_path))


@pytest.mark.parametrize("url", ["https://docs.google.com", "https://docs.google.com/",
                                 "https://docs.google.com//", "https://docs.google.com/?q=1"])
def test_a_root_path_is_refused(tmp_path, url):
    _urls(tmp_path / "gdocs.json", [url])
    with pytest.raises(ConfigError, match="no path"):
        load_runtime_configuration(_allowlist(tmp_path))


@pytest.mark.parametrize("url", ["ftp://docs.google.com/document/d/ABC",
                                 "file:///document/d/ABC",
                                 "javascript:alert(1)"])
def test_a_non_http_scheme_is_refused(tmp_path, url):
    _urls(tmp_path / "gdocs.json", [url])
    with pytest.raises(ConfigError, match="scheme must be http or https"):
        load_runtime_configuration(_allowlist(tmp_path))


def test_a_string_that_is_not_a_url_is_refused(tmp_path):
    _urls(tmp_path / "gdocs.json", ["/document/d/ABC"])
    with pytest.raises(ConfigError, match="is not a URL"):
        load_runtime_configuration(_allowlist(tmp_path))


def test_path_and_paths_from_together_are_refused(tmp_path):
    _urls(tmp_path / "gdocs.json", [DOC])
    f = _allowlist(tmp_path, extra="      path: ['^/document/.*']\n")
    with pytest.raises(ConfigError, match="mutually exclusive"):
        load_runtime_configuration(f)


def test_match_on_url_is_refused(tmp_path):
    _urls(tmp_path / "gdocs.json", [DOC])
    f = _allowlist(tmp_path, extra="      match_on: url\n")
    with pytest.raises(ConfigError, match="match_on: path"):
        load_runtime_configuration(f)


@pytest.mark.parametrize("value", ["''", "7", "[gdocs.json]"])
def test_a_non_string_value_is_refused(tmp_path, value):
    with pytest.raises(ConfigError, match="paths_from: must be a file path string"):
        load_runtime_configuration(_allowlist(tmp_path, value))


def test_not_accepted_on_read_overrides(tmp_path):
    f = tmp_path / "allowlist.yaml"
    f.write_text(
        "read:\n"
        "  website_overrides:\n"
        f"    {HOST}:\n"
        "      - paths_from: gdocs.json\n")
    with pytest.raises(ConfigError, match="unknown keys"):
        load_runtime_configuration(f)


def test_an_unexpanded_rule_never_reads_as_every_page():
    """A config built without the loader must not turn paths_from into 'any page'."""
    with pytest.raises(ValueError, match="paths_from must be expanded"):
        BrowdenRuntimeConfiguration(
            {"write-text": {HOST: [{"paths_from": "gdocs.json", "label": ".*"}]}})


# -- hot reload -------------------------------------------------------------------


def test_refresher_reloads_when_only_the_json_changes(tmp_path):
    allowlist = _allowlist(tmp_path)
    json_file = _urls(tmp_path / "gdocs.json", [DOC])
    r = RuntimeConfigurationRefresher.from_path(allowlist)
    assert not _granted(r.runtime_configuration, "/document/d/XYZ/edit")
    assert r.maybe_reload() is False   # nothing changed yet

    _urls(json_file, [DOC, "https://docs.google.com/document/d/XYZ/edit"])
    assert r.maybe_reload() is True
    assert _granted(r.runtime_configuration, "/document/d/XYZ/edit")
    assert _granted(r.runtime_configuration, "/document/d/ABC/edit")


def test_refresher_keeps_last_good_on_a_broken_json_then_recovers(tmp_path):
    allowlist = _allowlist(tmp_path)
    json_file = _urls(tmp_path / "gdocs.json", [DOC])
    r = RuntimeConfigurationRefresher.from_path(allowlist)
    good = r.runtime_configuration

    json_file.write_text('["https://docs.google.com/document/d/XYZ/edit",')   # mid-edit save
    assert r.maybe_reload() is False
    assert r.runtime_configuration is good
    assert r.maybe_reload() is False   # same broken file: not re-parsed into a swap

    _urls(json_file, [DOC, "https://docs.google.com/document/d/XYZ/edit"])
    assert r.maybe_reload() is True
    assert _granted(r.runtime_configuration, "/document/d/XYZ/edit")


def test_refresher_keeps_last_good_when_the_json_is_deleted(tmp_path):
    allowlist = _allowlist(tmp_path)
    json_file = _urls(tmp_path / "gdocs.json", [DOC])
    r = RuntimeConfigurationRefresher.from_path(allowlist)
    good = r.runtime_configuration
    json_file.unlink()
    assert r.maybe_reload() is False
    assert r.runtime_configuration is good
    assert _granted(r.runtime_configuration, "/document/d/ABC/edit")


def test_refresher_watches_a_file_a_failed_yaml_edit_newly_names(tmp_path):
    """The YAML is edited to name a file that is broken; fixing just that file
    (the YAML untouched) must still be picked up."""
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text("read:\n  enabled: true\n")
    r = RuntimeConfigurationRefresher.from_path(allowlist)
    good = r.runtime_configuration

    new_file = tmp_path / "gdocs.json"
    new_file.write_text("not json")
    _allowlist(tmp_path)   # now names gdocs.json
    assert r.maybe_reload() is False
    assert r.runtime_configuration is good

    _urls(new_file, [DOC])
    assert r.maybe_reload() is True
    assert _granted(r.runtime_configuration, "/document/d/ABC/edit")


def test_refresher_picks_up_a_missing_file_once_it_is_created(tmp_path):
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text("read:\n  enabled: true\n")
    r = RuntimeConfigurationRefresher.from_path(allowlist)
    _allowlist(tmp_path)                    # names gdocs.json, which doesn't exist yet
    assert r.maybe_reload() is False
    _urls(tmp_path / "gdocs.json", [DOC])
    assert r.maybe_reload() is True
    assert _granted(r.runtime_configuration, "/document/d/ABC/edit")


def test_upload_file_takes_it(tmp_path):
    _urls(tmp_path / "gdocs.json", [DOC])
    rc = load_runtime_configuration(_allowlist(tmp_path, action="upload-file"))
    assert _granted(rc, "/document/d/ABC/edit", "upload-file")
    assert not _granted(rc, "/document/d/OTHER/edit", "upload-file")


# -- every failure is a ConfigError -------------------------------------------------


def test_an_unknown_user_home_is_a_config_error(tmp_path):
    # RuntimeError from expanduser on POSIX; on Windows the guessed home just
    # doesn't exist. Either way the load refuses with a ConfigError.
    with pytest.raises(ConfigError):
        load_runtime_configuration(_allowlist(tmp_path, "~nosuchuser_browden_test/x.json"))


def test_a_nul_in_the_path_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="NUL"):
        load_runtime_configuration(_allowlist(tmp_path, '"gdocs\\0.json"'))


def test_too_deeply_nested_json_is_a_config_error(tmp_path):
    (tmp_path / "gdocs.json").write_text("[" * 100_000 + "]" * 100_000)
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_runtime_configuration(_allowlist(tmp_path))


def test_refresher_refuses_deeply_nested_json_and_stops_retrying(tmp_path):
    allowlist = _allowlist(tmp_path)
    json_file = _urls(tmp_path / "gdocs.json", [DOC])
    r = RuntimeConfigurationRefresher.from_path(allowlist)
    good = r.runtime_configuration
    json_file.write_text("[" * 100_000 + "]" * 100_000)
    assert r.maybe_reload() is False
    assert r.runtime_configuration is good
    assert r.maybe_reload() is False


def test_refresher_sees_a_same_size_replace_that_keeps_the_mtime(tmp_path):
    """Swapping one doc id for another of the same length via os.replace, with
    the old mtime preserved (cp -p / rsync -t), must still reload."""
    allowlist = _allowlist(tmp_path)
    json_file = _urls(tmp_path / "gdocs.json", ["https://docs.google.com/document/d/AAA"])
    r = RuntimeConfigurationRefresher.from_path(allowlist)
    assert _granted(r.runtime_configuration, "/document/d/AAA")

    old = json_file.stat()
    tmp = tmp_path / "gdocs.json.tmp"
    _urls(tmp, ["https://docs.google.com/document/d/BBB"])
    assert tmp.stat().st_size == old.st_size
    os.utime(tmp, ns=(old.st_atime_ns, old.st_mtime_ns))
    os.replace(tmp, json_file)
    assert json_file.stat().st_mtime_ns == old.st_mtime_ns

    assert r.maybe_reload() is True
    assert _granted(r.runtime_configuration, "/document/d/BBB")
    assert not _granted(r.runtime_configuration, "/document/d/AAA")   # revoked


# -- review follow-ups: the import is bounded, read once, and dotted keys work --

def test_a_file_over_the_size_cap_is_a_refused_config_not_a_memory_error(tmp_path):
    """An oversized list must fail as a ConfigError.

    The refresher treats only ConfigError as "refuse this reload, keep the last
    good config"; anything else reaches the poll loop's bare except, which logs
    and continues *without* recording the file, so the same unbounded read is
    retried every tick forever.
    """
    from browden.configs.loader.paths_from import MAX_IMPORT_BYTES
    allowlist = _allowlist(tmp_path)
    padding = "x" * 200
    urls = [f"https://{HOST}/document/d/{i}{padding}" for i in range(MAX_IMPORT_BYTES // 200 + 50)]
    big = _urls(tmp_path / "gdocs.json", urls)
    assert big.stat().st_size > MAX_IMPORT_BYTES

    with pytest.raises(ConfigError) as e:
        load_runtime_configuration(allowlist)
    assert "over the" in str(e.value) and "limit for an imported page list" in str(e.value)


def test_two_spellings_of_one_file_are_read_once(tmp_path):
    """Both rules must see the same snapshot, so the file is one cache key.

    Keyed on the unresolved path, ``gdocs.json`` and ``sub/../gdocs.json`` were
    two keys and two reads: an edit landing between them left one action judging
    the old list and the other the new one until the next poll.
    """
    (tmp_path / "sub").mkdir()
    _urls(tmp_path / "gdocs.json", [DOC])
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        f"write-text:\n"
        f"  {HOST}:\n"
        f"    - paths_from: gdocs.json\n"
        f"      label: '.*'\n"
        f"click:\n"
        f"  {HOST}:\n"
        f"    - paths_from: sub/../gdocs.json\n"
        f"      label: '.*'\n"
    )
    imports: dict = {}
    rc = load_runtime_configuration(allowlist, imports=imports)

    assert len(imports) == 1, f"one file, one import key: {list(imports)}"
    assert _granted(rc, "/document/d/ABC/edit")
    assert _granted(rc, "/document/d/ABC/edit", action="click")


def test_a_host_key_with_a_trailing_root_dot_accepts_its_own_documents(tmp_path):
    """``docs.google.com.`` and ``docs.google.com`` are the same host.

    The matcher's shared ``canonical_host`` drops the root dot, so a dotted key
    does govern the host's pages — but the expansion compared the raw parsed
    hosts and refused every entry with an error naming two hosts a reader would
    call identical.
    """
    _urls(tmp_path / "gdocs.json", [DOC])
    allowlist = tmp_path / "allowlist.yaml"
    allowlist.write_text(
        f"write-text:\n"
        f"  {HOST}.:\n"
        f"    - paths_from: gdocs.json\n"
        f"      label: '.*'\n"
    )
    rc = load_runtime_configuration(allowlist)
    assert _granted(rc, "/document/d/ABC/edit")
