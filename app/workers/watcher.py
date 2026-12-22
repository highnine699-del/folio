"""Watch the incoming scan folder and import files once they stop changing.

A watchdog observer reports new or changed files. Each supported file is then
watched until its size and modified time stay the same for ``settle_seconds``.
Only then is it passed to IngestService.import_file as the system actor, so a
file that is still being written is never imported early.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from app.errors import FolioError
from app.pipeline.receive import is_supported
from app.security.permissions import SYSTEM_ACTOR, ActorContext
from app.services.job_service import JobInfo

logger = logging.getLogger("folio.watcher")


def _ignored(path: Path) -> bool:
    name = path.name
    return name.startswith((".", "~$")) or not is_supported(path)


class _Handler(FileSystemEventHandler):
    def __init__(self, watcher: IncomingWatcher):
        super().__init__()
        self._watcher = watcher

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._watcher._schedule(Path(str(event.src_path)))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._watcher._schedule(Path(str(event.src_path)))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._watcher._schedule(Path(str(event.dest_path)))


class IncomingWatcher:
    def __init__(
        self,
        incoming_dir: Path | str,
        ingest,
        *,
        actor: ActorContext = SYSTEM_ACTOR,
        settle_seconds: float = 1.0,
        poll_interval: float = 0.2,
        on_result: Callable[[JobInfo], None] | None = None,
        dispatcher: object | None = None,
    ):
        self.incoming_dir = Path(incoming_dir)
        self._ingest = ingest
        self._actor = actor
        self.settle_seconds = settle_seconds
        self.poll_interval = poll_interval
        self._on_result = on_result
        self._dispatcher = dispatcher
        self._lock = threading.Lock()
        self._pending: set[Path] = set()
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._observer: Observer | None = None
        self._started = False

    @property
    def running(self) -> bool:
        return self._started and not self._stop.is_set()

    def start(self) -> None:
        """Start watching. Existing supported files are imported too."""
        if self._started:
            return
        self.incoming_dir.mkdir(parents=True, exist_ok=True)
        self._stop.clear()
        self._started = True
        observer = Observer()
        observer.daemon = True
        observer.schedule(_Handler(self), str(self.incoming_dir), recursive=False)
        observer.start()
        self._observer = observer
        try:
            existing = sorted(p for p in self.incoming_dir.iterdir() if p.is_file())
        except OSError:
            existing = []
        for path in existing:
            self._schedule(path)

    def stop(self) -> None:
        if not self._started:
            return
        self._stop.set()
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=2)
            except (RuntimeError, OSError, ValueError) as exc:  # pragma: no cover
                logger.debug("Watcher observer stop failed: %s", exc)
        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join(timeout=2)
        with self._lock:
            self._pending.clear()
            self._threads.clear()
        self._observer = None
        self._started = False

    def _schedule(self, path: Path) -> None:
        path = Path(path)
        if self._stop.is_set() or _ignored(path):
            return
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        with self._lock:
            if resolved in self._pending:
                return
            self._pending.add(resolved)
            thread = threading.Thread(
                target=self._watch_file,
                args=(resolved,),
                name=f"folio-watch-{resolved.name}",
                daemon=True,
            )
            self._threads.append(thread)
        thread.start()

    def _watch_file(self, path: Path) -> None:
        try:
            last_signature: tuple[int, int] | None = None
            stable_since = 0.0
            while not self._stop.is_set():
                try:
                    info = path.stat()
                except FileNotFoundError:
                    return
                except OSError:
                    return
                signature = (info.st_size, info.st_mtime_ns)
                now = time.monotonic()
                if signature != last_signature:
                    last_signature = signature
                    stable_since = now
                elif now - stable_since >= self.settle_seconds:
                    break
                if self._stop.wait(self.poll_interval):
                    return
            if self._stop.is_set():
                return
            try:
                job = self._ingest.import_file(self._actor, str(path), source="folder")
            except FolioError as exc:
                logger.info("Watcher skipped %s: %s", path.name, exc.message)
                return
            logger.info("Watcher imported %s as job %s", path.name, job.id)
            if self._on_result is not None:
                try:
                    self._on_result(job)
                except Exception:  # pragma: no cover - callback must not break watcher
                    logger.exception("Watcher result callback failed")
            if self._dispatcher is not None:
                try:
                    self._dispatcher.dispatch_trigger(
                        "new_file",
                        event_key=f"file:{job.id}",
                        connector="folder",
                        payload={"path": str(path), "job_id": job.id},
                        document_id=getattr(job, "document_id", None),
                    )
                except Exception as exc:  # noqa: BLE001 - dispatch must not break watcher
                    logger.warning(
                        "Could not dispatch new_file trigger: %s", type(exc).__name__
                    )
        finally:
            with self._lock:
                self._pending.discard(path)
                self._threads = [t for t in self._threads if t is not threading.current_thread()]
