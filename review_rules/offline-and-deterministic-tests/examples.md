# Examples

## Bad — a real download, with its checksum asserted

`test/e2e/test_setup_script.py::test_onetime_setup_installs_config_and_service`,
before the fix. Tranco was seeded; the PSL was not:

```python
# Pre-seed the Tranco snapshot so setup's fetch step is skipped ...
snapshot = config_dir / "tranco-top-400k.txt.gz"
...
# setup fetched the PSL (its snapshot wasn't pre-seeded) and recorded its
# checksum in the provenance block
assert re.search(r"^#\s*psl_checksum_sha256: [0-9a-f]{64}$", provenance, re.MULTILINE)
```

The comment states the dependency plainly, and the assertion *requires* the
fetch to have happened. Offline, this fails. During a publicsuffix.org outage,
this fails. The fix seeds both snapshots and asserts the skip branch:

```python
def _seed_snapshots(config_dir: Path) -> Path:
    import publicsuffix2
    ...
    shutil.copy(Path(publicsuffix2.__file__).resolve().parent / "public_suffix_list.dat",
                config_dir / "public_suffix_list.dat")
```

## Good — the remote file served from 127.0.0.1

`test/e2e/test_allowlist_reload.py` builds the whole on-disk layout the read
gate loads -- allowlist, a gzipped two-line Tranco snapshot, and the PSL copied
off the installed package -- so the gate exercises real data with no fetch:

```python
with gzip.open(d / "tranco-top-400k.txt.gz", "wt", encoding="utf-8") as fh:
    fh.write("\n".join(_SNAPSHOT) + "\n")
shutil.copy(Path(publicsuffix2.__file__).resolve().parent / "public_suffix_list.dat",
            d / "public_suffix_list.dat")
```

## Good — a faked urlopen, with a committed fixture

`test/unit/setup/test_fetch_tranco_pipeline.py` fakes `urlopen` to serve a
committed N=50 CSV, and exercises id-resolve -> download -> parse -> gzip write
-> `TrancoList` membership. Note where it lives: it touches no browser, no
server and no network, so `e2e-must-load-a-page` puts it under `test/unit/`.
It was misfiled in `test/e2e/` until the reconciliation moved it.
