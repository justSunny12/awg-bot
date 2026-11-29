"""_net.py — сеть модуля slots: разрешение собственного имени сервера в адрес из процесса агента и имя хоста
(порт сборки).

`Names.resolve(name)` — адреса IPv4 имени строками; DNS не ответил, ответил отказом или не уложился в `TIMEOUT` —
`OSError` (в том числе `TimeoutError`). Память ответов держит сама часть (`snapshot/srvep.py`, по монотонным часам
сборки), не порт. Исполнение — `Dns`: у `getaddrinfo` своего срока нет (системный — по 5 с на каждый сервер
`resolv.conf`), поэтому запрос идёт в отдельном потоке-демоне, а просроченный бросается: поток отвиснет сам и выход процесса
не держит.
"""
from __future__ import annotations

import socket
import threading
from typing import Any, Callable, Final, Protocol, TypeVar

T = TypeVar("T")


TIMEOUT: Final = 3.0                     # с на имя


class Names(Protocol):
    def resolve(self, name: str) -> list[str]:
        """Адреса IPv4 имени строками; не ответил — `OSError`."""
        ...

    def hostname(self) -> str:
        """Имя этого хоста, как его знает система (раздел `server` документа шлюзам); не узнать — пусто."""
        ...


class Dns:
    def __init__(self, *, timeout: float = TIMEOUT) -> None:
        self._timeout: Final = float(timeout)

    def resolve(self, name: str) -> list[str]:
        try:
            infos = _bounded(socket.getaddrinfo, name, None, socket.AF_INET, socket.SOCK_STREAM,
                                 timeout=self._timeout, name="awg-slots-names")
        except _Late:
            raise TimeoutError(f"{name}: DNS не ответил за {self._timeout:g} с") from None
        except UnicodeError as e:
            raise OSError(f"{name}: имя не по форме") from e
        return [str(i[4][0]) for i in infos]

    def hostname(self) -> str:
        try:
            return socket.gethostname().strip()
        except OSError:
            return ""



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
