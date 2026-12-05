"""The live runtime configuration: one loaded ``BrowdenRuntimeConfiguration``
plus periodic hot-reload.

The MCP server holds a single :class:`RuntimeConfigurationRefresher`. It owns the
current ``BrowdenRuntimeConfiguration`` and, while the server runs, re-stats the
backing config file (and every ``paths_from`` file it names) every few seconds
and swaps in a freshly-loaded one when any of them changes — so
an operator can tighten or loosen the gate without restarting the process.

Lock-free by RCU / atomic pointer swap: a ``BrowdenRuntimeConfiguration`` is
immutable after construction, and every reader (the tool layer) only ever *reads*
``.runtime_configuration`` and hands that frozen object to the stateless
validator functions. A reload never mutates in place — it builds a fresh
configuration off to the side and rebinds ``self._runtime_configuration``, a
single GIL-atomic attribute store.
No reader observes a torn policy; a call already in flight simply finishes
against the reference it read, so the swap needs no lock. That holds only
because every tool reads the configuration **once per request** and decides the
whole request against that one reference — a tool that read it twice, with an
``await`` in between, could be judged half by the old rules and half by the new
(see docs/design/gate-atomicity.md). Because the poller
runs as an ``asyncio`` task on the *same* event loop as the tools, the rebind
can't even interleave with a tool mid-statement.
"""
import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from ...common.logger import logger
from ...mcp.validator.runtime_configuration import BrowdenRuntimeConfiguration
from .file_signature import FileSignature, file_signature
from .loader import load_runtime_configuration
from .schema import ConfigError

# How often the poller re-stats the config file to hot-reload it.
DEFAULT_RELOAD_INTERVAL_SECONDS = 10


def _stat_signature(path: Path) -> FileSignature:
    """The change signature of ``path`` (see :func:`file_signature`), or None if it can't be stat'd."""
    return file_signature(path)


class RuntimeConfigurationRefresher:
    """Holds the live ``BrowdenRuntimeConfiguration``; hot-reloads it from its file.

    Build one with :meth:`from_path` to watch a file, or :meth:`static` to pin a
    fixed configuration (the import-time default and unit tests, which watch
    nothing). Read the current policy off :attr:`runtime_configuration`; call :meth:`run` (an async
    context manager) to poll for changes for the server's lifetime.

    Most settings need nothing more than the swap: the next request reads the new
    policy. A setting that is only applied when Chrome *starts* does — the
    browsers already running were launched under the old one. :meth:`on_reload`
    is how such a setting gets acted on: an owner registers a coroutine the
    poller awaits after each successful swap. The hook is deliberately
    inverted — this layer knows nothing about sessions or browsers, it only
    announces that the configuration changed, and the MCP server (which owns
    both sides) is what turns that into a browser restart.
    """

    def __init__(self, runtime_configuration: BrowdenRuntimeConfiguration, *,
                 path: Path | None, watched: dict[Path, FileSignature],
                 interval: float = DEFAULT_RELOAD_INTERVAL_SECONDS):
        self._runtime_configuration = runtime_configuration
        self._path = path
        self._interval = interval
        # Every file the last load attempt read — the allowlist itself plus each
        # `paths_from` file it named — with its signature as of that attempt.
        # Empty for a static refresher.
        self._watched = watched
        # Coroutines to await after a successful reload, in registration order.
        self._on_reload: list[Callable[[], Awaitable[None]]] = []

    @classmethod
    def from_path(cls, path: Path | str, *,
                  interval: float = DEFAULT_RELOAD_INTERVAL_SECONDS) -> "RuntimeConfigurationRefresher":
        """Load ``path`` now and return a refresher that watches it (and its imports) for edits."""
        path = Path(path).expanduser()
        # Signatures are taken before the reads: an edit racing the load then
        # differs from what was recorded, and the next poll reloads it.
        watched: dict[Path, FileSignature] = {path: _stat_signature(path)}
        imports: dict[Path, FileSignature] = {}
        runtime_configuration = load_runtime_configuration(path, imports=imports)
        return cls(runtime_configuration, path=path, watched={**imports, **watched},
                   interval=interval)

    @classmethod
    def static(cls, runtime_configuration: BrowdenRuntimeConfiguration
               ) -> "RuntimeConfigurationRefresher":
        """A refresher pinned to a fixed configuration — watches no file, never reloads."""
        return cls(runtime_configuration, path=None, watched={})

    @property
    def runtime_configuration(self) -> BrowdenRuntimeConfiguration:
        """The current policy. Reads the atomically-swapped reference (see module docstring)."""
        return self._runtime_configuration

    def on_reload(self, callback: "Callable[[], Awaitable[None]]") -> None:
        """Register a coroutine for the poller to await after each successful reload.

        For a setting that cannot be applied by the next request alone — one
        Chrome is only given on its command line, say — so that something has to
        go and act on the swap. Called with no arguments: a hook reads whatever
        it needs off :attr:`runtime_configuration`, which is already the new
        configuration by then.

        The swap never waits on a hook and is never undone by one: hooks run
        *after* it, and one that raises is logged and skipped (see
        :meth:`_notify_reloaded`). Registration is additive and order-preserving;
        a static refresher accepts hooks and simply never has cause to run them.
        """
        self._on_reload.append(callback)

    def maybe_reload(self) -> bool:
        """Hot-reload iff a watched file's stat signature changed.

        The watched files are the allowlist plus every ``paths_from`` file the
        *last load attempt* read — successful or not. Keeping a failed attempt's
        files matters: if an edit to the YAML names a broken JSON file, fixing
        that file (with the YAML untouched) must still trigger the retry.

        Fail-safe by design: a vanished or unreadable allowlist, or a config that
        no longer loads (a mid-edit save, invalid YAML, a missing or malformed
        ``paths_from`` file), leaves the last-good configuration in place — a
        security gate must never fall open or crash on a bad edit. Returns True
        only when a fresh configuration was actually swapped in.
        """
        if self._path is None:
            return False
        sig = _stat_signature(self._path)
        if sig is None:
            return False  # allowlist gone/unreadable — keep what we have
        current = {p: (sig if p == self._path else _stat_signature(p)) for p in self._watched}
        if current == self._watched:
            return False  # nothing changed since the last attempt
        imports: dict[Path, FileSignature] = {}
        try:
            new_runtime_configuration = load_runtime_configuration(self._path, imports=imports)
        except ConfigError as e:
            # Record the signatures so we don't re-parse the same broken files
            # every tick; the operator's next real edit changes one and we retry.
            self._watched = {**imports, self._path: sig}
            logger.warning(f"allowlist reload skipped, keeping last-good config: {e}")
            return False
        except BaseException:
            # Anything the loader did not turn into a ConfigError still has to
            # leave the attempt's files recorded, or the poll loop (which logs
            # and continues) re-reads the same failing files every tick forever.
            # The last-good config stays either way; this is about not thrashing.
            self._watched = {**imports, self._path: sig}
            raise
        self._runtime_configuration = new_runtime_configuration  # atomic RCU swap: readers see old-or-new, never torn
        self._watched = {**imports, self._path: sig}
        logger.info(f"Reloaded allowlist config from {self._path}")
        return True

    async def _notify_reloaded(self) -> None:
        """Await every :meth:`on_reload` hook, one bad one never costing the others.

        Runs on the poller's task, so a hook is a chance to act on the new
        configuration while nothing else is in flight — but it is also the
        poller: a hook that blocks delays the *next* re-stat, so one is expected
        to bound its own waiting (the session convergence hook gives up on a busy
        session rather than queueing behind it).
        """
        for callback in self._on_reload:
            try:
                await callback()
            except asyncio.CancelledError:
                raise  # shutdown cancelled the poller: propagate, never swallow
            except Exception as e:
                logger.warning(f"allowlist reload hook failed: {e}")

    async def _poll_loop(self) -> None:
        """Poll the watched config every ``interval``, hot-reload on change, then notify."""
        if self._path is None:
            return  # static refresher: nothing to watch
        while True:
            await asyncio.sleep(self._interval)
            try:
                reloaded = self.maybe_reload()
            except Exception as e:  # a single bad tick must never kill the poller
                logger.warning(f"allowlist reload tick failed: {e}")
                continue
            if reloaded:
                await self._notify_reloaded()

    @contextlib.asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        """Run the hot-reload poller for the duration of the ``async with`` block.

        Started on entry, cancelled cleanly on exit. A static refresher (no file)
        yields immediately with the poller task already finished — a harmless no-op.
        """
        task = asyncio.create_task(self._poll_loop())
        if self._path is not None:
            logger.info(f"Allowlist hot-reload poller started "
                        f"({self._interval}s interval, watching {self._path})")
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
