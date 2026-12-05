# Examples

## Bad — the subject is the browser's own semantics

`test/e2e/test_label_activation.py::test_radio_group_switches_between_labels`
(deleted in the test-reconciliation change):

```python
await session.click('label[for="stage2"]', id=page["id"], gate=OPEN_GATE)
await session.click('label[for="stage3"]', id=page["id"], gate=OPEN_GATE)
assert await _state(session, page["id"]) == "stage3:on"   # stage2 deselected
```

That a second radio deselects the first is Chrome implementing
`<input type=radio name=...>`. browden does nothing per-group, so this test
cannot fail unless `test_clicking_a_label_activates_its_hidden_input` -- which
pins the part browden does -- has already failed.

## Bad — the name claims a discrimination the setup cannot show

`test/e2e/test_screenshot.py::test_screenshot_captures_the_focused_tab`
(deleted):

```python
first = backend.new_blank_tab(); backend.navigate(DATA_URL, ...)
second = backend.new_blank_tab(); backend.navigate(DATA_URL, ...)   # same page!
png = backend.screenshot()
assert png.startswith(PNG_MAGIC)
```

Both tabs render `DATA_URL`, and the only assertion is the PNG magic number. It
passes if `screenshot()` grabs the right tab, the wrong tab, or always the
first. To earn its name it would have to render *different* pages and assert on
a pixel or a distinguishing crop.

## Good — only a browden change can move it

`test/e2e/test_insert_text.py::test_fill_clears_and_replaces_the_field`:

```python
res = await session.insert_text(selector, value, id=page["id"], gate=OPEN_GATE)
assert res["value"] == value
found = await session.query_selector(echo_id, id=page["id"], gate=OPEN_READ_GATE)
assert found["element"]["text"] == value
```

The page's echo is used, but the asserted value is the one browden sent. Delete
the `clear()` in `backend.insert_text_target` and the number case reads `"50"`
instead of `"0"` -- a browden line, named, that turns this red.

## Good — a fixture assertion as a precondition, not the subject

`test/e2e/test_upload_file.py::test_the_file_input_receives_the_file`:

```python
assert await _state(session, page["id"]) == "none"     # the echo channel works
res = await session.upload_file("#bill_file_expense", ...)
assert res["uploaded"] is True
assert await _state(session, page["id"]) == "bill_file_expense:lunch.txt:LUNCH-RECEIPT"
```

The first assertion is about the fixture, and that is fine: it is what makes the
third assertion meaningful rather than vacuously matching a page that never
changes. The third is about browden -- `send_keys(path)` loading the file and
firing `change`.
