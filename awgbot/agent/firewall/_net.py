"""_net.py — сеть модуля firewall: разрешение имён списка входа из процесса агента (порт сборки).

`Names.resolve(name)` — адреса имени (IPv4 и IPv6, без зоны IPv6); DNS не ответил, ответил отказом или не
уложился в `TIMEOUT` — `OSError` (в том числе `TimeoutError`). Память ответов и «DNS молчит — прежний ответ»
держит сам модуль (`spec/resolve.py`), не порт. Исполнение — `Dns`: у `getaddrinfo` своего срока нет
(системный — по 5 с на каждый сервер `resolv.conf`), поэтому запрос идёт в отдельном потоке, а просроченный
бросается: поток-демон отвиснет сам и выход процесса не держит.
"""
from __future__ import annotations

import socket
import threading
from typing import Any, Callable, Final, Protocol, TypeVar

T = TypeVar("T")


TIMEOUT: Final = 3.0                     # с на имя


class Names(Protocol):
    def resolve(self, name: str) -> list[str]:
        """Адреса имени по строкам; не ответил — `OSError`."""
        ...


class Dns:
    def __init__(self, *, timeout: float = TIMEOUT) -> None:
        self._timeout: Final = float(timeout)

    def resolve(self, name: str) -> list[str]:
        try:
            infos = _bounded(socket.getaddrinfo, name, None, 0, 0, socket.IPPROTO_TCP, timeout=self._timeout,
                                 name="awg-fw-names")
        except _Late:
            raise TimeoutError(f"{name}: DNS не ответил за {self._timeout:g} с") from None
        return sorted({str(i[4][0]).split("%")[0] for i in infos})



def _bounded(fn: Callable[..., T], *args: Any, timeout: float, name: str) -> T:
    """`fn(*args)` в потоке-демоне; не кончился за `timeout` — `TimeoutError` (поток отвиснет сам, выход
    процесса его не ждёт). Отказ `fn` — как есть."""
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
    if not done.wait(timeout):
        raise _Late(name)
    if "error" in box:
        raise box["error"]
    out: T = box["out"]
    return out


class _Late(TimeoutError):
    """Разрешение имени не уложилось в потолок."""


__all__ = ["Dns", "Names", "TIMEOUT"]
