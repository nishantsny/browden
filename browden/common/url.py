"""The one URL parser every gate reads a URL with.

browden decides whether the browser may go somewhere, so the only parse that can
be right is the browser's. ``urllib.parse`` is not that parse: it implements
RFC 3986-ish splitting, while browsers implement the WHATWG URL Standard, and
the two disagree in ways that are a gate bypass rather than a curiosity. All
three were measured against Chrome 158:

* **A backslash ends the authority.** Chrome reads
  ``https://evil.example\\@allowed.example/`` as host ``evil.example`` with path
  ``/@allowed.example/``; urllib keeps the span in ``netloc`` and splits userinfo
  at the last ``@``, reporting ``allowed.example``. The gate judged a host the
  browser would never fetch.
* **A backslash separates path segments**, so ``/x\\../checkout`` is requested as
  ``/checkout``; urllib leaves the spelling alone, and a rule for ``/checkout``
  did not match it.
* **A host is percent-decoded and UTS-46-mapped** before it is resolved, so
  ``ev%69l.example`` and fullwidth ``ｅvil.example`` both reach ``evil.example``;
  urllib reports them verbatim.

So :func:`parse_url` hands the gate the browser's answer: the host already
percent-decoded, UTS-46-mapped and punycoded; the path already resolved for
``.``, ``..``, ``%2e`` and ``\\``; and :attr:`ParsedUrl.href` as the browser
would serialize it.

**What this does not claim.** Chrome's own parser is GURL, not Ada. Both
implement the WHATWG standard and they agree on everything measured here, but
they are not the same code and have corner-case divergences. This is "parse by
the standard the browser follows", which is enormously closer than urllib, not a
proof of equality — so the normalization in ``allowlist._normalize_path`` and
``tranco.canonical_host`` stays as the matcher's own guarantee, for a caller that
hands those a raw host or path rather than one that came through here.
"""
from dataclasses import dataclass

from ..dependencies.ada import URL


@dataclass(frozen=True)
class ParsedUrl:
    """One URL, read the way a browser reads it.

    ``query`` and ``fragment`` carry no leading ``?`` / ``#``, matching the
    ``urllib.parse`` shape the rule matchers were written against (Ada's own
    ``search`` / ``hash`` include them).
    """
    scheme: str     # no trailing ':' ("https", "file", "chrome")
    host: str       # hostname: percent-decoded, UTS-46-mapped, punycoded, lower-cased
    path: str       # pathname: '.', '..', '%2e' and '\' already resolved
    query: str      # without the leading '?'
    fragment: str   # without the leading '#'
    href: str       # the browser's serialization — what it will actually request

    @property
    def has_host(self) -> bool:
        """Whether the URL names a host at all (``file://`` legitimately does not)."""
        return bool(self.host)


def parse_url(url: str, base: "str | None" = None) -> "ParsedUrl | None":
    """Parse ``url`` (optionally against ``base``), or ``None`` if it is not a URL.

    ``None`` means *no conforming parser can read this*, which is the browser
    refusing to load it — ``https://ev%5cil.example/`` for instance, whose host
    holds a forbidden code point once decoded. Callers treat that as a refusal:
    there is no host to judge, and the browser would not go there either.

    ``base`` resolves a relative reference the way the page would (an ``<a
    href>`` against the document it sits in), replacing ``urllib.parse.urljoin``
    — which resolves by different rules than the browser for the same inputs.
    """
    try:
        parsed = URL(url, base) if base is not None else URL(url)
    except (ValueError, TypeError):
        return None
    return ParsedUrl(
        scheme=parsed.protocol.rstrip(":").lower(),
        host=parsed.hostname,
        path=parsed.pathname,
        query=parsed.search[1:] if parsed.search else "",
        fragment=parsed.hash[1:] if parsed.hash else "",
        href=parsed.href,
    )
