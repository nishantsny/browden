"""Tranco top-sites membership — the popularity data behind the read allowlist.

Tranco (https://tranco-list.eu) is a research-grade ranking of the most-visited
domains, hardened against the day-to-day churn and manipulation that skew raw
popularity lists. We keep an offline snapshot of the top-N registrable domains
(1 million by default; see ``DEFAULT_TOP_N``) as ``tranco-top-400k.txt.gz`` — a
historical filename, kept stable so existing installs keep working — *next to
the allowlist config*, fetched
there by ``setup`` on first run (``setup/fetch_tranco.py``), never committed —
and treat membership as a coarse "this is an established site" signal for the
read gate. Popularity is a proxy for *established*, never a guarantee of *safe*
— a reputable domain can still serve attacker-controlled content (see README).

This module holds only the data: :class:`TrancoList` (exact membership over
registrable domains) and the shared :func:`canonical_host`. Reducing an arbitrary
host to its registrable domain via the Public Suffix List and testing it there is
:class:`~browden.mcp.validator.popularity.PopularityAllowlist`'s job.

The check is fully local: no network at request time.
"""
import gzip
import unicodedata
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from ...common.logger import logger

TRANCO_FILENAME = "tranco-top-400k.txt.gz"
DEFAULT_TOP_N = 1_000_000
# The snapshot lives next to the allowlist config; the loader passes that sibling
# path in. This is only the fallback for constructions that don't know a config
# dir (e.g. a bare BrowdenAccessRuleSet(dict)) — the standard ~/.browden.
DEFAULT_TRANCO_PATH = (Path("~/.browden") / TRANCO_FILENAME).expanduser()


# The three characters IDNA treats as label separators besides ``.`` itself.
# NFKC already folds U+FF0E (fullwidth) and U+FF61 (halfwidth ideographic, via
# U+3002) toward these, so mapping U+3002 afterwards covers all three.
_IDNA_LABEL_SEPARATORS = "\u3002"


def canonical_host(host: str) -> str:
    """Normalize a host for policy comparison. THE one canonicalizer, shared.

    Reduces a host the way the browser resolves it, so a rule and a request are
    compared on the same string. In order: percent-decode, apply NFKC and the
    IDNA label separators, strip surrounding whitespace, lower-case, drop a
    trailing root dot, remove a single leading ``www.``.

    The allowlist/denylist import this too (see ``allowlist.canonical_host``) so
    every gate compares hosts identically. Each step closes a spelling that
    reaches the same site in Chrome but missed a rule here:

    * **trailing root dot** — ``evil.com.`` must reduce to ``evil.com``, or it
      slips a denied host past the denylist while the browser still reaches it
      (finding H3).
    * **percent-encoding** — Chrome decodes the host before resolving it
      (measured on Chrome 158: ``http://12%37.0.0.1/x`` was fetched from
      ``127.0.0.1``), so ``ev%69l.example`` reached a denied host.
    * **compatibility forms** — Chrome applies UTS-46 mapping, which folds
      fullwidth and halfwidth forms to ASCII, so ``ｅvil.example`` and
      ``evil。example`` reached one too.

    NFKC is a close stand-in for UTS-46's mapping table, not a replacement for
    it: it covers the compatibility forms, and a spelling it does not fold is
    left as written, which matches no rule — denied for an allow decision, and a
    narrower gap than before for a deny one. Unicode is also not converted to
    punycode (that needs a full IDNA implementation and a dependency), so a
    Unicode-spelled IDN does not match a punycode Tranco entry; that direction
    fails closed.
    """
    host = unquote(host.strip())
    host = unicodedata.normalize("NFKC", host)
    for separator in _IDNA_LABEL_SEPARATORS:
        host = host.replace(separator, ".")
    host = host.strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


@lru_cache(maxsize=8)
def _load(path_str: str, tranco_top_n: int) -> frozenset[str]:
    """Read the first ``tranco_top_n`` domains from the gzipped snapshot (memoized).

    Degrades to an empty set (with a warning) if the snapshot is missing, so an
    uninstalled/mispathed data file means "Tranco matches nothing" rather than a
    crash — the denylist and website_overrides still apply.
    """
    if tranco_top_n <= 0:
        return frozenset()
    path = Path(path_str)
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            domains = []
            for i, line in enumerate(fh):
                if i >= tranco_top_n:
                    break
                domain = line.strip()
                if domain:
                    domains.append(domain)
        return frozenset(domains)
    except FileNotFoundError:
        logger.warning(f"Tranco snapshot not found at {path}; Tranco read-allowlisting is inert")
        return frozenset()


class TrancoList:
    """The Tranco top-N registrable domains as a fast membership set (data only).

    Pure data: it loads the snapshot and answers *exact* set membership over
    registrable domains (``google.com``, ``bbc.co.uk``). It deliberately does NOT
    reduce a host to its registrable domain — that PSL-aware step lives in
    :class:`~browden.mcp.validator.popularity.PopularityAllowlist`, which owns a
    ``TrancoList`` and does the reduction before consulting it.
    """

    def __init__(self, tranco_top_n: int = DEFAULT_TOP_N, path: Path | None = None):
        # path=None resolves the module-level default at call time (not at def
        # time), so tests can repoint DEFAULT_TRANCO_PATH at a fixture.
        self._top_n = tranco_top_n
        self._domains = _load(str(path if path is not None else DEFAULT_TRANCO_PATH), tranco_top_n)

    def __len__(self) -> int:
        return len(self._domains)

    def __contains__(self, registrable_domain: str) -> bool:
        """Exact membership: is ``registrable_domain`` one of the top-N entries?"""
        return registrable_domain in self._domains
