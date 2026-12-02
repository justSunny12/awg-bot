"""Канал линка стенда между процессами: каталог сокетов, где адрес линка — файл.

`LinkDir` исполняет оба шва транспорта канала: `listen` — шов слушателя сервера
(`slots.channel.transport.Transport`), `connect` — шов клиента шлюза (`gw.channel.transport.Transport`). Слушатель
сервера на `addr:port` связывает Unix-сокет `<каталог>/<addr>-<port>`; шлюз соединяется с тем же файлом. Файла нет
или его никто не слушает — `ConnectionRefusedError`, как у TCP без слушателя; файл уже есть — `OSError`, как у
занятого порта. Закрытый слушатель снимает свой файл, поэтому `listening()` — это перечень файлов-сокетов каталога.

Роли пары — в разных процессах, поэтому всё общее лежит в файлах: куда шлюз соединялся (`dialed`, по порядку) —
строками журнала набора в том же каталоге, который читает мир. Сам `LinkDir` — только путь: его можно передать в
процесс роли как есть.
"""
from __future__ import annotations

import errno
import ipaddress
import os
import select
import socket
import stat
import threading
from dataclasses import dataclass
from pathlib import Path

from awgbot.agent.gw.channel import transport as gw_transport
from awgbot.agent.slots.channel import transport as srv_transport

DIALED = ".dialed"                   # журнал набора шлюзов: строка «адрес порт» на каждое соединение


def other(addr: str) -> str:
    """Второй адрес /30 линка: сервер слушает свой, шлюз приходит со своего."""
    net = ipaddress.ip_network(f"{addr}/30", strict=False)
    return next((str(h) for h in net.hosts() if str(h) != addr), addr)


class _Listener:
    """Слушатель сервера на файле адреса линка. Закрытие будит ждущий `accept` сразу — через свою пару сокетов:
    закрытый из другого потока слушающий сокет `select` будит не везде (Linux ждёт до срока)."""

    def __init__(self, sock: socket.socket, path: Path, addr: str) -> None:
        self._sock = sock
        self._path = path
        self._addr = addr
        self._ino = os.stat(path).st_ino
        self._wake_r, self._wake_w = socket.socketpair()
        self._closed = threading.Event()
        self._lock = threading.Lock()

    def accept(self, timeout_s: float) -> srv_transport.Conn | None:
        if self._closed.is_set():
            return None
        try:
            ready, _, _ = select.select([self._sock, self._wake_r], [], [], timeout_s)
        except (OSError, ValueError):
            return None
        if self._closed.is_set() or self._sock not in ready:
            return None
        try:
            sock, _ = self._sock.accept()
        except (BlockingIOError, InterruptedError):
            return None
        except OSError as e:
            if e.errno in (errno.EBADF, errno.EINVAL) or self._closed.is_set():
                return None
            raise
        return srv_transport.SockConn(sock, local=self._addr, peer=other(self._addr))

    def close(self) -> None:
        with self._lock:
            if self._closed.is_set():
                return
            self._closed.set()
        try:
            self._wake_w.send(b"x")
        except OSError:
            pass
        # файл снимается, только если это всё ещё наш сокет: после снятия адрес мог занять другой слушатель
        try:
            if os.stat(self._path).st_ino == self._ino:
                os.unlink(self._path)
        except FileNotFoundError:
            pass
        for s in (self._sock, self._wake_w, self._wake_r):
            try:
                s.close()
            except OSError:
                pass


@dataclass(frozen=True)
class LinkDir:
    """Каталог сокетов линка: `listen` — сервер, `connect` — шлюз, `listening`/`dialed` — для мира."""
    path: Path

    def _file(self, addr: str, port: int) -> Path:
        return Path(self.path) / f"{addr}-{int(port)}"

    def listen(self, addr: str, port: int) -> srv_transport.Listener:
        Path(self.path).mkdir(parents=True, exist_ok=True)
        where = self._file(addr, port)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(str(where))                  # файл уже есть — EADDRINUSE: адрес слушают
            sock.listen(srv_transport.BACKLOG)
            sock.setblocking(False)
        except OSError:
            sock.close()
            raise
        return _Listener(sock, where, addr)

    def connect(self, addr: str, port: int, timeout_s: float) -> gw_transport.Conn:
        Path(self.path).mkdir(parents=True, exist_ok=True)
        line = f"{addr} {int(port)}\n".encode()
        fd = os.open(Path(self.path) / DIALED, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line)                     # одна короткая запись с O_APPEND — строки процессов не рвутся
        finally:
            os.close(fd)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(float(timeout_s))
            sock.connect(str(self._file(addr, port)))
        except FileNotFoundError:
            sock.close()
            raise ConnectionRefusedError(errno.ECONNREFUSED, f"{addr}:{port} никто не слушает") from None
        except OSError:
            sock.close()
            raise
        return gw_transport.SockConn(sock)

    def listening(self) -> list[tuple[str, int]]:
        """Адреса и порты, которые сейчас слушают, по порядку."""
        found: list[tuple[str, int]] = []
        try:
            entries = list(os.scandir(self.path))
        except FileNotFoundError:
            return found
        for entry in entries:
            if not stat.S_ISSOCK(entry.stat(follow_symlinks=False).st_mode):
                continue
            addr, _, port = entry.name.rpartition("-")
            found.append((addr, int(port)))
        return sorted(found)

    @property
    def dialed(self) -> list[tuple[str, int]]:
        """Куда шлюзы соединялись (адрес, порт), по порядку набора — из всех процессов."""
        try:
            text = (Path(self.path) / DIALED).read_text()
        except FileNotFoundError:
            return []
        out: list[tuple[str, int]] = []
        for row in text.splitlines():
            addr, port = row.split(" ")
            out.append((addr, int(port)))
        return out


__all__ = ["DIALED", "LinkDir", "other"]
