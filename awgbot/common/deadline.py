"""deadline.py — вызов со сроком в потоке-демоне: одна сущность для всех, кто ждёт то, у чего своего срока нет.

Резолвер системы (`getaddrinfo`) своего срока не знает (по 5 с на каждую попытку к каждому серверу
`resolv.conf`), поэтому вызов идёт в отдельном потоке, а спросивший ждёт его не дольше срока: не уложился —
`Late`, поток отвиснет сам и выход процесса не держит. Модуль без сетевых библиотек: его берут и служба хоста,
и агент, а клиенты HTTP, IMAP и SMTP (`net4`) нужны только агенту.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class Late(TimeoutError):
    """Вызов в потоке не уложился в срок (`bounded`)."""


def bounded(fn: Callable[..., T], *args: Any, timeout: float, name: str) -> T:
    """`fn(*args)` в потоке-демоне `name`; не кончился за `timeout` — `Late` (`TimeoutError`; поток
    отвиснет сам, выход процесса его не ждёт). Отказ `fn` — как есть."""
    box: dict[str, Any] = {}
    done = threading.Event()

    def run() -> None:
        try:
            box["out"] = fn(*args)
        except BaseException as e:                       # noqa: BLE001 — отказ отдаётся спросившему как есть
            box["error"] = e
        finally:
            done.set()

    threading.Thread(target=run, name=name, daemon=True).start()
    if not done.wait(max(0.0, timeout)):
        raise Late(name)
    if "error" in box:
        raise box["error"]
    out: T = box["out"]
    return out


__all__ = ["Late", "bounded"]
