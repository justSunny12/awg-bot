"""netns.py — сокет в чужом сетевом пространстве и привязка сокета к интерфейсу.

Оба приёма требуют прав (`setns` — CAP_SYS_ADMIN; `SO_BINDTODEVICE` до Linux 5.7 —
CAP_NET_RAW), поэтому живут у службы хоста: процесс агента получает готовый
сокет дескриптором (операция `net.socket`) и сам в пространство не входит.

`listen_in(path, make)` — создать сокет внутри пространства. Переход `setns`
действует только на вызвавший поток, поэтому сокет создаёт отдельный поток:
входит в пространство, зовёт `make()` (там — `socket()` и `bind()`), возвращается
в своё пространство и отдаёт сокет. Сокет остаётся принадлежать пространству, где
создан, — так же, как UDP-сокет интерфейса WireGuard остаётся у хоста после
переноса интерфейса в зону. Пространство снято и поднято заново — сокет остаётся
в прежнем: заново его просит вызывающий.

На не-Linux (тесты на macOS) входа нет: `NetnsError` со словом `netns`. Тесты
подменяют `listen_in` и `bind_device` на этом модуле — исполнитель зовёт их
через имя модуля в момент вызова.
"""
from __future__ import annotations

import os
import socket
import threading
from typing import Any, Callable, Final, TypeVar

T = TypeVar("T")

NETNS_DIR: Final = "/run/netns"
CLONE_NEWNET: Final = 0x40000000
SO_BINDTODEVICE: Final = int(getattr(socket, "SO_BINDTODEVICE", 25))   # в модуле socket macOS его нет


class NetnsError(OSError):
    """Пространство недоступно: нет файла, нет права, не Linux. `why` — кодовое
    слово для отказа операции: `netns` (входа нет — не Linux), `no_ns` (файла
    пространства нет), `ns` (своё или чужое не открылось, вход не удался);
    `errno` — как у исходной ошибки ОС; текст — для журнала службы хоста."""

    def __init__(self, why: str, err: int = 0, text: str = "") -> None:
        super().__init__(err, text or why)
        self.why = why

    def __str__(self) -> str:
        return str(self.strerror)


def path_of(name: str) -> str:
    """Путь к файлу именованного пространства (`ip netns add`)."""
    return os.path.join(NETNS_DIR, str(name))


def listen_in(path: str, make: Callable[[], T]) -> T:
    """Выполнить `make()` в пространстве `path` и вернуть результат (сокет).
    Поток возвращается в своё пространство в любом случае; ошибка `make()` —
    наружу как есть."""
    setns = getattr(os, "setns", None)
    if setns is None:
        raise NetnsError("netns", 0, "сетевые пространства — только Linux")
    result: dict[str, Any] = {}

    def body() -> None:
        try:
            own = os.open("/proc/self/task/%d/ns/net" % threading.get_native_id(), os.O_RDONLY)
        except OSError as e:
            result["error"] = NetnsError("ns", e.errno or 0, f"своё пространство не открылось: {e}")
            return
        try:
            try:
                target = os.open(path, os.O_RDONLY)
            except FileNotFoundError as e:
                result["error"] = NetnsError("no_ns", e.errno or 0, f"пространство {path} недоступно: {e}")
                return
            except OSError as e:
                result["error"] = NetnsError("ns", e.errno or 0, f"пространство {path} недоступно: {e}")
                return
            try:
                setns(target, CLONE_NEWNET)
            except OSError as e:
                result["error"] = NetnsError("ns", e.errno or 0, f"вход в {path} не удался: {e}")
                return
            finally:
                os.close(target)
            try:
                result["value"] = make()
            except Exception as e:  # noqa: BLE001 — любая ошибка make — наружу как есть
                result["error"] = e
            finally:
                setns(own, CLONE_NEWNET)
        finally:
            os.close(own)

    t = threading.Thread(target=body, name="netns-listen", daemon=True)
    t.start()
    t.join()
    if "error" in result:
        raise result["error"]
    return result["value"]  # type: ignore[no-any-return]


def bind_device(sock: socket.socket, iface: str) -> None:
    """Привязать сокет к интерфейсу: принимает и шлёт только через него. Отказ —
    `OSError` как есть (вызывающий называет его причиной, а не глотает)."""
    sock.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, iface.encode() + b"\x00")
