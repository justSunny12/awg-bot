"""socks.py — сокеты зондов кворума: по сокету на интерфейс зонда в пространстве зондов (открывает служба хоста), отправка
проб и приём ответов долгой задачей `gw.reserve.probes`.

Сокеты встают тактом голосующего после подъёма интерфейсов зондов (`ensure`): сокет, попрошенный раньше, служба хоста
привязать не может — адреса ещё нет. Адрес, которого у пространства ещё нет (`EADDRNOTAVAIL` сразу после подъёма
интерфейса), — один повтор тут же; второй отказ — строка журнала и повтор не раньше `RETRY_S`. Сокет зонда, у которого
сменился свой адрес, закрывается и открывается заново; раздел кворума снят или узла нет — такт закрывает все (план
пуст). Задача ждёт ответы сроком ввода-вывода (`Net.wait`), а не часами;
ответ отдаёт голосующему (`on_reply`).
"""
from __future__ import annotations

import errno
import threading
from typing import Callable, Final, Mapping

from awgbot.agent.gw.reserve._ctx import Ctx, log
from awgbot.agent.gw.reserve._net import POLL_S, Datagram
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.types import Addr4

RETRY_S: Final = 30                              # сокет зонда не создался — заново не раньше


def _no_addr(e: Exception) -> bool:
    if isinstance(e, HostRefused):
        return "EADDRNOTAVAIL" in e.refusal.detail.split()
    return isinstance(e, OSError) and e.errno == errno.EADDRNOTAVAIL


class Socks:
    def __init__(self, ctx: Ctx, on_reply: Callable[[str, bytes], None]) -> None:
        self._c: Final = ctx
        self._on_reply: Final = on_reply
        self._lock: Final = threading.Lock()
        self._socks: dict[str, tuple[str, Datagram]] = {}      # зонд → (свой адрес, сокет)
        self._failed: dict[str, float] = {}                    # зонд → когда сокет не создался

    def ensure(self, want: Mapping[str, str]) -> None:
        """Сокеты по плану «зонд → свой адрес»: лишние и со сменившимся адресом закрыты, недостающие открыты."""
        with self._lock:
            for name in list(self._socks):
                if name not in want or self._socks[name][0] != want[name]:
                    self._socks.pop(name)[1].close()
                    log.info("quorum: сокет зонда %s закрыт", name)
            todo = [(n, a) for n, a in want.items() if n not in self._socks and a]
        now = self._c.mono()
        for name, addr in todo:
            with self._lock:
                if now - self._failed.get(name, -1e18) < RETRY_S:
                    continue
            try:
                sock = self._open(addr)
            except (HostRefused, OSError) as e:          # пространства ещё нет, адрес не поднят
                with self._lock:
                    self._failed[name] = now
                log.info("quorum: сокет зонда %s не создался: %s", name, e)
                continue
            with self._lock:
                self._failed.pop(name, None)
                old = self._socks.pop(name, None)
                self._socks[name] = (addr, sock)
            if old is not None:
                old[1].close()
            log.info("quorum: сокет зонда %s открыт (%s)", name, addr)

    def _open(self, addr: str) -> Datagram:
        try:
            return self._c.net.probe(Addr4(addr))
        except (HostRefused, OSError) as e:
            if not _no_addr(e):
                raise
        return self._c.net.probe(Addr4(addr))            # адрес встаёт следом за ответом подъёма — один повтор

    def send(self, name: str, data: bytes, to: tuple[str, int]) -> bool:
        """Проба ушла из сокета зонда; `False` — сокета нет или отправка отказала."""
        with self._lock:
            ent = self._socks.get(name)
        if ent is None:
            return False
        try:
            ent[1].send(data, to)
        except OSError as e:
            log.info("quorum: проба %s не ушла: %s", name, e)
            return False
        return True

    def run(self, stop: threading.Event) -> None:
        """Долгая задача: ответы на пробы — голосующему, пока процесс не остановлен; на выходе сокеты закрыты."""
        try:
            while not stop.is_set():
                with self._lock:
                    items = [(n, s) for n, (_a, s) in self._socks.items()]
                ready = self._c.net.wait([s for _n, s in items], POLL_S)
                for name, sock in items:
                    if sock not in ready:
                        continue
                    while True:
                        try:
                            data = sock.recv()
                        except OSError:
                            break
                        if data is None:
                            break
                        try:
                            self._on_reply(name, data)
                        except Exception as e:            # noqa: BLE001 — разбор ответа задачу не роняет
                            log.info("quorum: ответ зонду %s не разобран: %s", name, e)
        finally:
            self.close()

    def close(self) -> None:
        with self._lock:
            socks, self._socks = list(self._socks.values()), {}
        for _addr, sock in socks:
            sock.close()


__all__ = ["RETRY_S", "Socks"]
