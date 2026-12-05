# Examples

## Bad — reload the module, patch its privates

`test/e2e/test_dom_cache_invalidation.py::test_invalidate_is_not_read_gated_but_reads_still_are`
(deleted in the test-reconciliation change):

```python
import importlib
from unittest.mock import patch
...
server = importlib.reload(browden.mcp.server)
with patch.object(server, "_store", store), patch.object(server, "_refresher", refresher):
    ...
```

The property under test is real and worth pinning. The seam is not: `_store`
and `_refresher` are the module's own internals, the reload leaks into later
tests, and a rewiring of the server would leave this test green while the
behaviour changed. The same claim belongs over `test/unit/mcp/gated_fakes.py`.

## Good — fake the WebElement, run the real method

`test/unit/web_navigator/selenium_chrome/test_backend.py`, the backend's own
displayed check:

```python
class FakeTarget:
    def __init__(self, displayed): self._displayed, self.sent = displayed, []
    def is_displayed(self): return self._displayed
    def is_enabled(self): return True
    def send_keys(self, value): self.sent.append(value)
...
with pytest.raises(ValueError, match="not visible"):
    backend.upload_file_target(ref, "/tmp/clip.mp4")
assert el.sent == []                       # nothing reached the browser
```

`upload_file_target` and the `_vet` it calls both run for real. Delete the
`require_displayed` argument in the source and this fails — which is the point,
and is how it was verified.

## Good — inject the clock, not a patched global

`test/e2e/test_idle_reaper.py` and `test/unit/web_navigator/test_session.py`
both pass the interval and the clock into the manager:

```python
BrowserSessionManager(backend, namespace="e2e", start_reaper=reaper,
                      reap_interval_seconds=lambda: REAP_INTERVAL,
                      software_webgl=lambda: config["software_webgl"])
```

The config value is a callable the test owns, so "the operator edited the file"
is expressible without touching a module global — and the same seam serves the
unit test with a fake backend and the e2e test with a real Chrome.
