import pytest

from browden.mcp.validator import (
    BrowdenAccessRuleSet,
    HostRuleMatcher,
    ReadPolicy,
    ValidationError,
    ensure_url_allowed,
    validate_and_ensure_same_origin,
    validate_url,
)


@pytest.fixture
def amazon_only() -> HostRuleMatcher:
    """Restrictive allowlist matching the original production policy."""
    return HostRuleMatcher.create_allowlist(
        {
            "amazon.com": [
                "^/$",
                "^/gp/your-account/order-history/?$",
                "^/dp/[A-Z0-9]{10}/?$",
                "^/[^/]+/dp/[A-Z0-9]{10}/?$",
            ]
        }
    )


@pytest.fixture
def wildcard() -> HostRuleMatcher:
    return HostRuleMatcher.create_allowlist({"*": [".*"]})


def test_bare_domain_normalized(amazon_only):
    # The browser's serialization, which gives a host-only URL its root path.
    assert validate_url("amazon.com", amazon_only) == "https://amazon.com/"


def test_homepage_allowed_with_trailing_slash(amazon_only):
    assert validate_url("https://amazon.com/", amazon_only) == "https://amazon.com/"


def test_www_host_matches_allowlist(amazon_only):
    assert validate_url("https://www.amazon.com/", amazon_only) == "https://www.amazon.com/"


def test_order_history_allowed(amazon_only):
    url = "https://www.amazon.com/gp/your-account/order-history"
    assert validate_url(url, amazon_only) == url


def test_product_dp_allowed(amazon_only):
    url = "https://www.amazon.com/dp/B09B8V1LZ3"
    assert validate_url(url, amazon_only) == url


def test_product_slug_dp_allowed(amazon_only):
    url = "https://www.amazon.com/Amazon-Echo-Dot-5th-Gen/dp/B09B8V1LZ3"
    assert validate_url(url, amazon_only) == url


def test_query_preserved_for_allowlisted_url(amazon_only):
    url = "https://www.amazon.com/dp/B09B8V1LZ3?th=1&ref=foo"
    assert validate_url(url, amazon_only) == url


def test_fragment_preserved_for_allowlisted_url(amazon_only):
    url = "https://amazon.com/#deals"
    assert validate_url(url, amazon_only) == url


def test_space_in_query_is_percent_encoded(amazon_only):
    # A space is not a URL character: the browser encodes it before requesting,
    # and validate_url returns what the browser will actually use. The space is
    # carried, not dropped — it is simply spelled %20.
    url = "https://amazon.com/?q=hello world"
    assert validate_url(url, amazon_only) == "https://amazon.com/?q=hello%20world"


def test_non_allowlisted_path_rejected(amazon_only):
    with pytest.raises(ValidationError, match="not on allowlist"):
        validate_url("https://amazon.com/orders", amazon_only)


def test_non_allowlisted_host_rejected(amazon_only):
    with pytest.raises(ValidationError, match="not on allowlist"):
        validate_url("https://evil.example.com/", amazon_only)


def test_host_less_special_scheme_url_rejected(amazon_only):
    # "http://" names no host, which makes it unparseable for a special scheme —
    # the browser will not load it, so the parser's refusal is the right one.
    with pytest.raises(ValidationError, match="not a URL the browser can load"):
        validate_url("http://", amazon_only)


def test_parseable_url_with_no_host_rejected(amazon_only):
    # A non-special scheme parses with an empty host, and there is then nothing
    # to gate — only file:// is allowed to be authority-less (it is gated on its
    # path instead). Note a string with no "://" at all never reaches here:
    # validate_url prepends https:// to it first, by design.
    with pytest.raises(ValidationError, match="no host"):
        validate_url("foo://", amazon_only)


def test_empty_string_rejected(amazon_only):
    with pytest.raises(ValidationError):
        validate_url("", amazon_only)


def test_wildcard_host_allows_unknown(wildcard):
    url = "https://anything.example.com/whatever/path"
    assert validate_url(url, wildcard) == url


def test_wildcard_host_only_used_when_specific_host_absent():
    matcher = HostRuleMatcher.create_allowlist({"amazon.com": ["^/$"], "*": [".*"]})
    # Specific host has its own (narrow) rules — fallback NOT used.
    with pytest.raises(ValidationError):
        validate_url("https://amazon.com/orders", matcher)
    # Unknown host falls through to wildcard.
    assert validate_url("https://other.example.com/anything", matcher) == "https://other.example.com/anything"


def test_validate_url_passes_browser_internal_tabs_through(amazon_only):
    # about:blank and the browser new-tab page are special-cased before any gating —
    # returned as-is even under a restrictive allowlist, never coerced to https://.
    assert validate_url("about:blank", amazon_only) == "about:blank"
    assert validate_url("chrome://new-tab-page/", amazon_only) == "chrome://new-tab-page/"


# -- ensure_url_allowed (the read-tool gate, H2) ------------------------------

_READ = BrowdenAccessRuleSet({
    "read": {"enabled": True, "tranco": {"enabled": False},
             "website_overrides": {"amazon.com": [".*"]}},
})
_DENIED = BrowdenAccessRuleSet({"denylist": {"amazon.com": [".*"]}})
AMAZON = "https://www.amazon.com/dp/B0FBRRM2VQ"


def test_ensure_url_allowed_true_for_allowed_host():
    assert ensure_url_allowed(_READ, AMAZON) is True


def test_ensure_url_allowed_false_for_denied_host():
    assert ensure_url_allowed(_READ, "https://evil.example.com/x") is False


def test_ensure_url_allowed_false_under_denylist():
    assert ensure_url_allowed(_DENIED, AMAZON) is False


def test_ensure_url_allowed_true_for_browser_internal_tabs():
    # A not-yet-navigated tab is readable even under a host-specific policy or a
    # denylist — validate_url special-cases about:blank / the new-tab page.
    for u in ("about:blank", "chrome://new-tab-page/"):
        assert ensure_url_allowed(_READ, u) is True
        assert ensure_url_allowed(_DENIED, u) is True


# -- M2: scheme allowlisting on the read policy -------------------------------

def _read_policy(overrides: dict) -> ReadPolicy:
    """A ReadPolicy whose website_overrides are ``overrides`` (Tranco off)."""
    return BrowdenAccessRuleSet({"read": {"website_overrides": overrides}}).read_policy


def test_https_always_allowed_on_read_policy():
    rp = _read_policy({"*": [".*"]})
    assert validate_url("https://anything.example.com/x", rp) == "https://anything.example.com/x"


def test_non_https_rejected_by_default_even_with_open_web():
    # website_overrides "*": [".*"] opens the whole web for reads, but only over
    # https — file:// / ftp:// / plaintext http on a non-named host stay blocked.
    rp = _read_policy({"*": [".*"]})
    for url in ("file:///etc/passwd", "ftp://ftp.example.com/x", "http://example.com/"):
        with pytest.raises(ValidationError, match="scheme not allowed"):
            validate_url(url, rp)


def test_http_re_enabled_by_explicit_localhost_override():
    rp = _read_policy({"localhost": [".*"]})
    url = "http://localhost:8000/status"
    assert validate_url(url, rp) == url


def test_file_re_enabled_by_explicit_empty_host_override():
    # file:///… carries an empty host; scoping it needs an explicit "" entry.
    rp = _read_policy({"": ["^/home/me/.*"]})
    assert validate_url("file:///home/me/notes.txt", rp) == "file:///home/me/notes.txt"
    with pytest.raises(ValidationError, match="not on allowlist"):
        validate_url("file:///etc/passwd", rp)  # scheme ok, path not allowed


def test_wildcard_override_does_not_re_enable_non_https():
    # "*" opens hosts for https but is NOT an explicit per-host opt-in, so it must
    # not silently re-enable file:// or plaintext http for arbitrary hosts.
    rp = _read_policy({"*": [".*"]})
    with pytest.raises(ValidationError, match="scheme not allowed"):
        validate_url("http://localhost:8000/x", rp)
    with pytest.raises(ValidationError, match="scheme not allowed"):
        validate_url("file:///home/me/notes.txt", rp)


# -- validate_and_ensure_same_origin (v1 same-origin iframe gate) ------------------------

def test_frame_entry_allows_same_origin_read_allowed():
    rp = _read_policy({"*": [".*"]})
    assert validate_and_ensure_same_origin("https://app.example.com/page",
                                "https://app.example.com/api/widget", rp) is None


@pytest.mark.parametrize("top,frame", [
    ("https://example.com/p", "https://www.example.com/inner"),   # www. is another host
    ("https://example.com/p", "http://example.com/inner"),        # another scheme
    ("https://example.com/p", "https://example.com:8443/inner"),  # another port
])
def test_frame_entry_is_exact_origin(top, frame):
    # Same-origin is the browser's boundary — scheme, host and port — not the read
    # policy's host canonicalization (which drops a leading www.). example.com is
    # named, so even its plain-http page is readable: only same-origin can refuse.
    rp = _read_policy({"*": [".*"], "example.com": [".*"]})
    with pytest.raises(ValidationError, match="cross-origin"):
        validate_and_ensure_same_origin(top, frame, rp)


def test_frame_entry_treats_an_explicit_default_port_as_the_same_origin():
    rp = _read_policy({"*": [".*"]})
    assert validate_and_ensure_same_origin("https://example.com/p",
                                           "https://example.com:443/inner", rp) is None


def test_frame_entry_refuses_cross_origin_even_when_read_allowed():
    rp = _read_policy({"*": [".*"]})  # the whole (https) web is readable...
    with pytest.raises(ValidationError, match="cross-origin"):
        # ...but a different-host frame is still refused in v1.
        validate_and_ensure_same_origin("https://app.example.com/p",
                             "https://ads.other.com/frame", rp)


def test_frame_entry_refuses_frame_document_not_read_allowed():
    # Same host (same-origin) but the frame's path is off the read allowlist: the
    # read gate fails before same-origin can admit it.
    rp = _read_policy({"app.example.com": ["^/ok"]})
    with pytest.raises(ValidationError, match="not on allowlist"):
        validate_and_ensure_same_origin("https://app.example.com/ok",
                             "https://app.example.com/blocked", rp)


def test_frame_entry_refuses_non_https_frame_document():
    rp = _read_policy({"*": [".*"]})
    with pytest.raises(ValidationError, match="scheme not allowed"):
        validate_and_ensure_same_origin("https://app.example.com/p",
                             "http://app.example.com/inner", rp)


# -- hidden_frames: which hidden iframes switch_to_frame may enter -------------

def test_hidden_frame_selectors_come_from_the_rules_matching_the_page():
    from browden.mcp.validator import BrowdenAccessRuleSet, frame_gate, hidden_frame_selectors
    rules = BrowdenAccessRuleSet({
        "denylist": {"docs.example": ["^/denied$"]},
        "read": {"enabled": True, "tranco": {"enabled": False},
                 "website_overrides": {"docs.example": [".*"]}},
        "write-text": {"docs.example": [
            {"path": ["^/doc/A$"], "label": ".*", "hidden_frames": ["iframe.tet"]}]},
        "press-key": {"docs.example": [
            {"path": ["^/doc/A$"], "label": ".*", "keys": ["Enter"],
             "hidden_frames": ["iframe.tet", "iframe.other"]},
            {"path": ["^/denied$"], "label": ".*", "keys": ["Enter"], "hidden_frames": ["*"]}]},
    })
    assert hidden_frame_selectors(rules, "https://docs.example/doc/A") == ("iframe.tet", "iframe.other")
    assert frame_gate(rules).hidden_frames("https://docs.example/doc/A") == ("iframe.tet", "iframe.other")
    assert hidden_frame_selectors(rules, "https://docs.example/doc/B") == ()
    assert hidden_frame_selectors(rules, "https://docs.example/denied") == ()   # denylist wins


def test_allow_all_may_enter_any_hidden_frame():
    from browden.mcp.validator import BrowdenRuntimeConfiguration, hidden_frame_selectors
    scratch = BrowdenRuntimeConfiguration({"profiles": {"/p/scratch": {
        "allow_all": True, "read": {"tranco": {"enabled": False}}}}}).access_rules_for("/p/scratch")
    assert hidden_frame_selectors(scratch, "https://any.test/page") == ("*",)


def test_allow_all_does_not_relax_same_origin_frame_entry():
    # allow_all opens every hidden frame (above) and every read, but the frame
    # boundary is the browser's own: a cross-origin embed stays out of reach, so
    # a scratch profile can't be talked into reading an ad or chat widget.
    from browden.mcp.validator import BrowdenRuntimeConfiguration, frame_gate
    scratch = BrowdenRuntimeConfiguration({"profiles": {"/p/scratch": {
        "allow_all": True, "read": {"tranco": {"enabled": False}}}}}).access_rules_for("/p/scratch")
    gate = frame_gate(scratch)
    assert gate.check_landed("https://docs.example/doc/A",
                             "https://docs.example/widget") is None   # same origin: entered
    with pytest.raises(ValidationError, match="cross-origin"):
        gate.check_landed("https://docs.example/doc/A", "https://chat.other.example/embed")


def test_validate_url_refuses_a_hash_route_denied_by_a_match_on_url_rule():
    # End to end: validate_url already passed the query and fragment to the read
    # policy; the denylist veto inside it now sees them too.
    rs = BrowdenAccessRuleSet({
        "read": {"enabled": False},
        "denylist": {"app.example": [{"path": ["^/#/admin.*"], "match_on": "url"}]},
    })
    with pytest.raises(ValidationError, match="not on allowlist"):
        validate_url("https://app.example/#/admin/users", rs.read_policy)
    assert validate_url("https://app.example/#/profile", rs.read_policy)
# -- the gate reads a URL the way the browser does ---------------------------
#
# urllib.parse implements different rules than every browser, and three of the
# differences were allowlist bypasses. These pin the *host and path the gate
# judges*, not merely "it refused": a refusal could come from the wrong reason
# and still pass. All three were measured against Chrome 158 — see
# browden/common/url.py.

def test_backslash_authority_is_read_as_the_browser_reads_it(amazon_only, wildcard):
    # A backslash ENDS the authority, so this URL names evil.example, not
    # amazon.com. urllib reported amazon.com (userinfo split at the last '@'),
    # which the gate then allowed while Chrome fetched evil.example.
    url = "https://evil.example\\@amazon.com/"
    with pytest.raises(ValidationError, match="not on allowlist"):
        validate_url(url, amazon_only)
    # Under an allow-everything policy it is admitted — but as the host it really
    # names, and the URL handed to the browser says so.
    assert validate_url(url, wildcard) == "https://evil.example/@amazon.com/"


def test_backslash_path_segments_are_resolved(wildcard):
    # `\` separates path segments, so Chrome requests /checkout here.
    rs = BrowdenAccessRuleSet({"read": {"enabled": False},
                               "denylist": {"shop.example": ["^/checkout"]}})
    assert not ensure_url_allowed(rs, "https://shop.example/x\\../checkout")
    assert validate_url("https://shop.example/x\\../checkout", wildcard) \
        == "https://shop.example/checkout"


def test_percent_encoded_host_is_decoded(wildcard):
    # A host is percent-decoded before it is resolved, so this names evil.example.
    rs = BrowdenAccessRuleSet({"read": {"enabled": False},
                               "denylist": {"evil.example": [".*"]}})
    assert not ensure_url_allowed(rs, "https://ev%69l.example/x")
    assert validate_url("https://ev%69l.example/x", wildcard) == "https://evil.example/x"


def test_compatibility_forms_in_a_host_are_mapped(wildcard):
    # UTS-46 folds fullwidth forms and the alternative label separators.
    assert validate_url("https://ｅvil.example/", wildcard) == "https://evil.example/"
    assert validate_url("https://evil.example。x/", wildcard) == "https://evil.example.x/"


def test_unicode_host_is_punycoded(wildcard):
    assert validate_url("https://bücher.example/", wildcard) \
        == "https://xn--bcher-kva.example/"


def test_a_url_no_browser_can_load_is_refused(wildcard):
    # The decoded backslash is a forbidden host code point, so a conforming
    # parser refuses the URL outright and Chrome never loads it. There is no
    # host to judge, so the gate refuses rather than guessing at one.
    with pytest.raises(ValidationError, match="not a URL the browser can load"):
        validate_url("https://ev%5cil.example/x", wildcard)


def test_dot_segments_and_encoded_dots_are_still_resolved(wildcard):
    # The M1 cases, now the parser's job rather than _normalize_path's.
    assert validate_url("https://shop.example/x/../checkout", wildcard) \
        == "https://shop.example/checkout"
    assert validate_url("https://shop.example/%2e%2e/checkout", wildcard) \
        == "https://shop.example/checkout"


def test_a_scheme_bearing_url_with_no_slashes_is_refused_by_its_own_spelling(wildcard):
    # `data:text/html,...` has no "://", so the bare-host convenience prepends
    # https:// and the result is unloadable. It is refused, and the message
    # quotes what the caller passed rather than the mangled form.
    with pytest.raises(ValidationError, match=r"not a URL the browser can load: data:text/html"):
        validate_url("data:text/html,<h1>Hi</h1>", wildcard)


def test_a_bare_host_with_a_port_still_works(wildcard):
    # The reason the prepend is a dumb "://" test: under WHATWG these parse as a
    # scheme with an empty host, so a parse-first heuristic would refuse them.
    assert validate_url("localhost:3000", wildcard) == "https://localhost:3000/"
    assert validate_url("amazon.com:8443/dp/x", wildcard) == "https://amazon.com:8443/dp/x"
