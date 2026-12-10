"""_watch.py — наблюдатель каталога настроек: правка файла руками подхватывается без перезапуска.

Наблюдаются каталоги частей, где лежат файлы раскладки (`agent/`, `bot/`). Событие файловой системы
о файле `.yaml` — повод сверки; пачка событий схлопывается паузой `DEBOUNCE_S` (редакторы пишут в
несколько шагов: временный файл и переименование). Пока идёт своя запись (`Files.self_writing` ядра),
сверка не идёт, но повод не бросается: событие в это время может быть и правкой руками — сверка
откладывается до конца своей записи. Сверка после своей записи безвредна: записанное уже принято,
изменений нет. Наблюдатель не стартовал (нет `inotify`, каталога) — строка журнала: правка руками подхватится
при перезапуске.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable, Final, Sequence, cast

log = logging.getLogger("awgbot.agent.settings")

DEBOUNCE_S: Final = 1.0


class Watch:
    """Наблюдатель над каталогами `dirs`; `fire` — сверка, `busy` — идёт своя запись."""

    def __init__(self, dirs: Sequence[Path], fire: Callable[[], None], busy: Callable[[], bool]) -> None:
        self._dirs: Final = tuple(dict.fromkeys(dirs))
        self._fire: Final = fire
        self._busy: Final = busy
        self._lock: Final = threading.Lock()
        self._timer: threading.Timer | None = None
        self._stopped = False                            # после `stop` сверок нет: ни по событию, ни отложенных
        self._observer: Any = None

    def poke(self, path: str) -> None:
        """Событие о файле `.yaml` — сверка после паузы (идёт своя запись — после неё)."""
        if not path.endswith(".yaml"):
            return
        self._later()

    def nudge(self) -> None:
        """Сверка без события — тем же путём, что после события: пауза, своя запись, одна сверка за раз."""
        self._later()

    def _later(self) -> None:
        with self._lock:
            if self._stopped:
                return                                   # идущая сверка или опоздавшее событие не ставят новую
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(DEBOUNCE_S, self._run)
            self._timer.daemon = True
            self._timer.start()

    def _run(self) -> None:
        if self._busy():
            self._later()                                # своя запись ещё идёт: правку руками в ней не терять
            return
        try:
            self._fire()
        except Exception:                                # noqa: BLE001 — сверка не роняет наблюдатель
            log.exception("сверка настроек после правки руками не прошла")

    def start(self) -> None:
        try:
            from watchdog.observers import Observer
        except ImportError as e:
            log.warning("наблюдатель настроек не стартовал (%s) — правка руками подхватится при перезапуске", e)
            return
        dirs = [d for d in self._dirs if d.is_dir()]
        try:
            observer = Observer()
            handler = _Handler(self)
            for d in dirs:
                # исполнитель зовёт у получателя только `dispatch`; наследника класса библиотеки нет
                observer.schedule(cast(Any, handler), str(d), recursive=False)
            observer.daemon = True
            observer.start()
        except Exception as e:                           # noqa: BLE001 — нет inotify, нет прав: без наблюдателя
            log.warning("наблюдатель настроек не стартовал (%s) — правка руками подхватится при перезапуске", e)
            return
        self._observer = observer
        log.info("настройки: слежу за %s", ", ".join(str(d) for d in dirs) or "(каталогов нет)")

    def stop(self) -> None:
        observer, self._observer = self._observer, None
        if observer is not None:
            observer.stop()
            observer.join(timeout=3)
        with self._lock:
            self._stopped = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None


# виды событий наблюдателя, которые значат правку файла (имена — как их называет библиотека наблюдателя)
_CHANGES: Final = frozenset({"modified", "created", "moved", "deleted", "attrib", "closed"})


class _Handler:
    """Получатель событий наблюдателя: исполнитель зовёт `dispatch(event)` у любого объекта
    (композиция вместо наследника класса библиотеки)."""

    def __init__(self, watch: Watch) -> None:
        self._watch: Final = watch

    def dispatch(self, event: Any) -> None:
        if getattr(event, "is_directory", False):
            return
        if getattr(event, "event_type", "") not in _CHANGES:
            # открытие и закрытие без записи — чтение, а не правка: сверка сама читает файлы, и событие чтения
            # запускало бы следующую сверку без конца
            return
        for path in (getattr(event, "src_path", ""), getattr(event, "dest_path", "")):
            self._watch.poke(path.decode() if isinstance(path, bytes) else str(path or ""))


__all__ = ["DEBOUNCE_S", "Watch"]
