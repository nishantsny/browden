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
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from ...common.logger import logger
from ...dependencies.ada import idna_to_ascii

TRANCO_FILENAME = "tranco-top-400k.txt.gz"
DEFAULT_TOP_N = 1_000_000
# The snapshot lives next to the allowlist config; the loader passes that sibling
# path in. This is only the fallback for constructions that don't know a config
# dir (e.g. a bare BrowdenAccessRuleSet(dict)) — the standard ~/.browden.
DEFAULT_TRANCO_PATH = (Path("~/.browden") / TRANCO_FILENAME).expanduser()


def canonical_host(host: str) -> str:
    """Normalize a host for policy comparison. THE one canonicalizer, shared.

    A *rule key* is a string the operator typed, which no URL parser ever sees,
    so the reduction the browser applies to a host has to be applied here too or
    keys and lookups compare different things. In order: percent-decode, then
    UTS-46 + punycode via the URL library's own IDNA mapping
    (:func:`~browden.dependencies.ada.idna_to_ascii` — the same mapping the
    parser applies to a URL's host), then lower-case, drop a trailing root dot,
    and remove a single leading ``www.``.

    Every gate imports this (see ``allowlist.canonical_host``), so all of them
    compare hosts the way the browser resolves them:

    * **trailing root dot** — ``evil.com.`` reduces to ``evil.com``, or it slips
      a denied host past the denylist while the browser still reaches it
      (finding H3). The URL library deliberately keeps the dot, so this stays
      browden's own step.
    * **percent-encoding** — a host is percent-decoded before it is resolved
      (measured on Chrome 158: ``http://12%37.0.0.1/x`` was fetched from
      ``127.0.0.1``), so ``ev%69l.example`` must not read as a different host
      from ``evil.example``.
    * **compatibility forms and IDN** — ``ｅvil.example``, ``evil。example`` and
      ``bücher.example`` reduce the way the browser reduces them, the last to
      its punycode ``xn--`` form. A host arriving from
      :func:`~browden.common.url.parse_url` is already in that form, so a rule
      key written in Unicode and a request for the same site now meet.

    ``idna_to_ascii`` is lenient: a string it cannot map (``*``, the empty host,
    anything malformed) comes back as written, so the wildcard key and the
    authority-less ``file://`` host pass through untouched.
    """
    host = unquote(host.strip())
    host = idna_to_ascii(host).decode("utf-8", "replace")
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
