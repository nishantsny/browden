"""Anti-corruption wrapper around the PyPI `ada-url` package.

Ada is a WHATWG-conformant URL parser (the one Node uses internally). browden
gates on *where the browser will actually go*, so the gate has to read a URL the
way the browser reads it — see ``browden/common/url.py`` for what that buys and
what it does not.

``URL`` is the parser; ``idna_to_ascii`` is the UTS-46 + punycode host mapping
the browser applies before resolving a host, which
``mcp.validator.tranco.canonical_host`` needs for rule keys the parser never
sees.
"""
from ada_url import URL, idna_to_ascii

__all__ = ["URL", "idna_to_ascii"]
