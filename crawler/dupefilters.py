from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

try:
    from scrapy.dupefilters import BaseDupeFilter
except ImportError:
    class BaseDupeFilter:  # type: ignore[no-redef]
        """Minimal stub so this module can be imported without Scrapy installed.

        Used in unit-test environments where Scrapy is not a dependency.
        Production code always runs with Scrapy present.
        """

        def __init__(self, path: Optional[str] = None, debug: bool = False) -> None:
            self.debug = debug

        @classmethod
        def from_settings(cls, settings: Any) -> "BaseDupeFilter":
            return cls()

        def request_seen(self, request: Any) -> bool:
            return False

        def open(self) -> None:
            pass

        def close(self, reason: str = "") -> None:
            pass

        def log(self, request: Any, reason: str = "") -> None:
            pass

from .utils import normalize_url


class NormalizedDupeFilter(BaseDupeFilter):
    def __init__(self, path: Optional[str] = None, debug: bool = False):
        super().__init__(path, debug)
        self.fingerprints = set()
        self.logger = logging.getLogger(self.__class__.__name__)

    @classmethod
    def from_settings(cls, settings):
        return cls()

    def request_seen(self, request):
        # build a fingerprint based on normalized URL + method
        normalized = normalize_url(request.url)
        fp = f"{request.method}:{normalized}"
        if fp in self.fingerprints:
            return True
        self.fingerprints.add(fp)
        return False

    def open(self):
        pass

    def close(self, reason: str = ""):
        pass

    def log(self, request, reason: str = ""):
        if self.debug:
            self.logger.debug(f"Filtered duplicate request: {request} ({reason})")


class PersistentDupeFilter(NormalizedDupeFilter):
    """NormalizedDupeFilter that persists the seen-fingerprints set to disk.

    The fingerprints are written to ``<JOBDIR>/requests.seen`` as a JSON array
    when the spider closes.  On the next run, they are reloaded so URLs that
    were already visited in a prior run are not re-crawled.

    This mirrors the convention of Scrapy's built-in ``RFPDupeFilter`` — set
    ``JOBDIR`` in ``scrapy_settings.py`` and switch ``DUPEFILTER_CLASS`` to
    ``"crawler.dupefilters.PersistentDupeFilter"`` to enable resumable crawls.

    When ``JOBDIR`` is not configured the filter behaves identically to
    :class:`NormalizedDupeFilter` (in-memory only, no persistence).
    """

    def __init__(self, path: Optional[str] = None, debug: bool = False) -> None:
        super().__init__(path, debug)
        self._seen_path: Path | None = (
            Path(path) / "requests.seen" if path else None
        )

    @classmethod
    def from_settings(cls, settings) -> "PersistentDupeFilter":
        jobdir: str | None = settings.get("JOBDIR")
        debug: bool = settings.getbool("DUPEFILTER_DEBUG", False)
        return cls(path=jobdir, debug=debug)

    def open(self) -> None:
        """Load previously persisted fingerprints on spider start."""
        if self._seen_path is None or not self._seen_path.exists():
            return
        try:
            data = json.loads(self._seen_path.read_text(encoding="utf-8"))
            self.fingerprints = set(data)
            self.logger.info(
                "PersistentDupeFilter: resumed with %d fingerprints from %s",
                len(self.fingerprints),
                self._seen_path,
            )
        except Exception as exc:
            self.logger.warning(
                "PersistentDupeFilter: could not load %s — starting fresh (%s)",
                self._seen_path,
                exc,
            )

    def close(self, reason: str = "") -> None:
        """Persist fingerprints to disk on spider close."""
        if self._seen_path is None:
            return
        try:
            self._seen_path.parent.mkdir(parents=True, exist_ok=True)
            self._seen_path.write_text(
                json.dumps(list(self.fingerprints), ensure_ascii=True),
                encoding="utf-8",
            )
            self.logger.info(
                "PersistentDupeFilter: saved %d fingerprints to %s",
                len(self.fingerprints),
                self._seen_path,
            )
        except Exception as exc:
            self.logger.warning(
                "PersistentDupeFilter: could not save to %s (%s)",
                self._seen_path,
                exc,
            )
