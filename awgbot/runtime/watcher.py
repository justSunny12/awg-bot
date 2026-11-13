"""
watcher.py — вотчдог за конфигом сервера (awg0.conf): чужая правка файла →
реконсиляция состояния бота с ним.

Что наблюдать, решает awg.watch_root(): каталог конфигов интерфейса
(ensure_watching() перепривязывается, если наблюдатель умер, — её зовёт тик
монитора). Два механизма разом: inotify для скорости и mtime-сетка
раз в POLL_NET_SECONDS как страховка на случай, если события не доходят.

Тонкости:
  • дебаунс (правка идёт не одним write) — ждём тишины;
  • игнор самозаписи — awg.is_writing() True, пока бот сам правит файлы, и
    ещё немного после (last_self_write), чтобы сетка не приняла её за чужую;
  • каталог конфигов — root: процессу без прав inotify на нём не поднимается, а
    время правки не видно — сетка тогда сверяет отпечаток конфига без ключей,
    который отдаёт служба хоста.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time as _time
from typing import Callable, Optional

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from awgbot.infra import awg
from awgbot.common import config

log = logging.getLogger("awgbot.watcher")

_WATCHED_NAMES = {f"{config.AWG_INTERFACE}.conf"}


def _stamp(path: str) -> object:
    """Отметка файла для сетки: время правки (системный вызов, без программ). Каталог
    конфигов — root: процессу без прав его не видно (`EACCES`), и тогда отметка —
    отпечаток конфига без ключей у службы хоста (тот же такт сетки). Не узнать —
    `None`: ход сетки пропускается, отметка прежняя."""
    try:
        return os.stat(path).st_mtime
    except PermissionError:
        pass
    except OSError:
        return None
    from awgbot.infra import hostfiles
    name = os.path.basename(path).removesuffix(".conf")
    try:
        return "core:" + hashlib.sha256(hostfiles.open_text(name).encode("utf-8", "surrogateescape")).hexdigest()
    except (OSError, hostfiles.HostFilesRefused):
        return None


class _Handler(FileSystemEventHandler):
    def __init__(self, trigger: Callable[[], None]):
        self._trigger = trigger

    def on_any_event(self, event):
        if awg.is_writing():                         # это наша собственная запись
            return
        name = os.path.basename(getattr(event, "src_path", "") or "")
        dest = os.path.basename(getattr(event, "dest_path", "") or "")
        if name in _WATCHED_NAMES or dest in _WATCHED_NAMES:
            self._trigger()


class AwgWatcher:
    """Гибридный наблюдатель: inotify (миллисекунды) + страховочная mtime-сетка.

    inotify может не сработать на конкретном ядре или ФС — поэтому параллельно раз в
    POLL_NET_SECONDS сверяем mtime файлов через os.stat по тому же пути. Это
    системный вызов (микросекунды, ноль сабпроцессов). Худшая задержка при
    неработающем inotify — один интервал сетки; при работающем — сетка молчит
    (mtime уже совпадает к моменту её прохода после дебаунса реконсиляции).

    on_change — thread-safe колбэк (вызывается после дебаунса).
    """

    POLL_NET_SECONDS = 10

    def __init__(self, on_change: Callable[[], None],
                 debounce: float = config.WATCHER_DEBOUNCE_SECONDS):
        self._on_change = on_change
        self._debounce = debounce
        self._observer: Optional[Observer] = None
        self._path: Optional[str] = None
        self._timer: Optional[threading.Timer] = None
        self._lock = threading.Lock()
        self._mtimes: dict[str, object] = {}
        self._inotify_failed = False                 # inotify не поднялся: не перепривязывать каждый тик
        self._net_stop = threading.Event()
        self._net_thread: Optional[threading.Thread] = None

    def alive(self) -> bool:
        """Жив ли inotify-наблюдатель (для монитора: ребайнд только по надобности).
        mtime-сетка живёт отдельным потоком и не учитывается — она страховка."""
        return self._observer is not None and self._observer.is_alive()

    def ensure_watching(self) -> None:
        """(Пере)подключает наблюдение к каталогу файлов awg. Идемпотентно: если
        путь не изменился и наблюдатель жив — ничего не делает.

        Привязка к пути каталога конфигов.
        """
        path = awg.watch_root()
        if path is None:
            return
        if path == self._path and (self._inotify_failed or (self._observer is not None
                                                            and self._observer.is_alive())):
            # тот же путь: либо наблюдатель жив, либо inotify тут не работает и
            # держит только mtime-сетка — переписывать её базу каждый тик значило
            # глотать чужую правку конфига за ≤10 с до тика
            return
        self._inotify_failed = False
        self._stop_observer()
        if not os.path.isdir(path):
            log.warning("Путь наблюдения недоступен: %s", path)
            return
        self._path = path
        self._snapshot_mtimes()                      # база для сетки под новый путь
        try:
            obs = Observer()
            obs.schedule(_Handler(self._trigger), path, recursive=False)
            obs.start()
            self._observer = obs
            log.info("Вотчдог подключён к %s", path)
        except Exception as e:                       # noqa: BLE001
            self._inotify_failed = True
            log.warning("Не удалось запустить inotify (работает mtime-сетка): %s", e)
        if self._net_thread is None:
            self._net_thread = threading.Thread(
                target=self._net_loop, daemon=True, name="awg-mtime-net")
            self._net_thread.start()

    # ── страховочная mtime-сетка ─────────────────────────────────────────────

    def _watched_paths(self) -> list[str]:
        if self._path is None:
            return []
        return [os.path.join(self._path, name) for name in _WATCHED_NAMES]

    def _snapshot_mtimes(self) -> None:
        for p in self._watched_paths():
            got = _stamp(p)
            if got is None:
                self._mtimes.pop(p, None)
            else:
                self._mtimes[p] = got

    def _net_loop(self) -> None:
        while not self._net_stop.wait(self.POLL_NET_SECONDS):
            try:
                changed = False
                for p in self._watched_paths():
                    m = _stamp(p)
                    if m is None:                    # PID устарел — ждём ребайнда
                        continue
                    if self._mtimes.get(p) != m:
                        self._mtimes[p] = m
                        changed = True
                if not changed:
                    continue
                # это наша собственная запись? (идёт сейчас или только что закончилась)
                if awg.is_writing() or (
                        _time.time() - awg.last_self_write()
                        < self.POLL_NET_SECONDS + self._debounce):
                    continue                          # mtime уже обновлён выше — молчим
                self._trigger()
            except Exception as e:                   # noqa: BLE001
                log.debug("mtime-сетка: %s", e)

    def _trigger(self) -> None:
        """Дебаунс: перезапускаем таймер на каждое событие, срабатываем в тишине."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self._debounce, self._fire)
            self._timer.daemon = True
            self._timer.start()

    def _fire(self) -> None:
        try:
            self._on_change()
        except Exception as e:                       # noqa: BLE001
            log.warning("on_change: %s", e)

    def _stop_observer(self) -> None:
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=3)
            except Exception:                        # noqa: BLE001
                pass
            self._observer = None

    def stop(self) -> None:
        self._net_stop.set()
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
        self._stop_observer()


__all__ = ["AwgWatcher"]
