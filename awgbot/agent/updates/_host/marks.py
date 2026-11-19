"""marks.py — метки установщика в каталоге данных агента: чтение, запись атомарно, снятие.

Отказ ОС на чтении — «метки нет» со строкой журнала; на записи — `False` со строкой журнала: решает вызывающий.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Final

log = logging.getLogger("awgbot.agent.updates")

INSTALLED_DIGEST: Final = "installed-digest"
GUARD: Final = "update-guard"
OK: Final = "update-ok"
ROLLED: Final = "update-rolled-back"
FIRST_FAILED: Final = "update-first-failed"
ABORTED: Final = "update-aborted"
_MAX: Final = 64 * 1024


class Marks:
    def __init__(self, root: Path | None) -> None:
        self._root: Final = root

    def _path(self, name: str) -> Path | None:
        return None if self._root is None else self._root / name

    def _text(self, name: str) -> str | None:
        path = self._path(name)
        if path is None:
            return None
        try:
            return path.read_bytes()[:_MAX].decode("utf-8", errors="replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            log.warning("метка %s не прочитана: %s", name, e)
            return None

    def _drop(self, name: str) -> None:
        path = self._path(name)
        if path is None:
            return
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("метка %s не убрана: %s", name, e)

    def _write(self, name: str, text: str) -> bool:
        path = self._path(name)
        if path is None:
            return False
        try:
            fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{name}.")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(tmp, 0o600)
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as e:
            log.warning("метка %s не записана: %s", name, e)
            return False
        return True

    def _json(self, name: str) -> dict[str, Any] | None:
        raw = self._text(name)
        if raw is None:
            return None
        try:
            got = json.loads(raw)
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    # ── метки ────────────────────────────────────────────────────────────────

    def digest_take(self) -> str | None:
        raw = self._text(INSTALLED_DIGEST)
        if raw is None:
            return None
        self._drop(INSTALLED_DIGEST)
        return raw.strip()

    def guard_armed(self) -> bool:
        path = self._path(GUARD)
        return path is not None and path.exists()

    def ok_put(self, text: str) -> bool:
        return self._write(OK, text)

    def rolled(self) -> dict[str, Any]:
        return self._json(ROLLED) or {}

    def rolled_put(self, mark: dict[str, Any]) -> bool:
        return self._write(ROLLED, json.dumps(mark, ensure_ascii=False) + "\n")

    def rolled_drop(self, at: str) -> None:
        if str(self.rolled().get("at") or "") == str(at or ""):
            self._drop(ROLLED)

    def first_failed_take(self) -> str | None:
        raw = self._text(FIRST_FAILED)
        if raw is None:
            return None
        self._drop(FIRST_FAILED)
        return (raw.split() or [""])[0][:32]

    def aborted_take(self) -> dict[str, Any] | None:
        got = self._json(ABORTED)
        if got is None:
            return None
        self._drop(ABORTED)
        return got


__all__ = ["ABORTED", "FIRST_FAILED", "GUARD", "INSTALLED_DIGEST", "Marks", "OK", "ROLLED"]
