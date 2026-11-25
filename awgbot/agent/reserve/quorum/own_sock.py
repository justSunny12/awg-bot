"""own_sock.py — сокет одного своего зонда кворума: открытие с повтором, отправка пробы, чтение ответов без ожидания.

Сокет открывает служба хоста на своём адресе зонда (порт и интерфейс не называются: адрес стоит на единственном
интерфейсе пространства зондов). Отказ открытия повторяется тут же один раз — адрес интерфейса встаёт следом за
ответом подъёма зонда, — а дальше не чаще `PROBE_SOCK_RETRY_S`: до удачи зонд слеп, и сторона лидера узнаёт об этом
по каждой неушедшей пробе.

Открытый сокет, чей шов бросает исключение `LOST_AFTER` раз подряд у отправки либо у чтения, потерян: пространство
зондов пересоздано, дескриптор смотрит в прежнее. Он закрывается, и открытие идёт по тому же сроку повтора, что после
отказа. Ответ `False` у отправки и «пусто» у чтения — не исключение: счёт они сбрасывают.

Все входы зовёт сторона голосующих под своим замком входа; отметка «открыт» — одно присваивание, её читают и без него.
Строки журнала — кодами, раз на эпизод интерфейса: при первом сбое шага и снова только после его удачи.
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.model import PROBE_SOCK_RETRY_S
from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.reserve.quorum.sock_model import DRAIN_MAX
from awgbot.proto.types import Addr4, IfName, Port

log = logging.getLogger("awgbot.agent.reserve")

# исключений шва подряд у одного дела: меньше — разовый сбой ядра, с которого сокет не открывают заново
LOST_AFTER: Final = 3


class ProbeSock:
    def __init__(self, name: IfName, host: QuorumHost, dgram: Dgram, mono: Callable[[], float]) -> None:
        self._name: Final = name
        self._host: Final = host
        self._dgram: Final = dgram                       # один объект шва на сокет зонда
        self._mono: Final = mono
        self._opened = False
        self._refused_at: float | None = None
        self._send_errs = 0                              # исключений отправки подряд
        self._recv_errs = 0                              # исключений чтения подряд
        self._told: set[str] = set()                     # коды шагов, чей сбой уже назван

    @property
    def opened(self) -> bool:
        return self._opened

    def open(self, addr: Addr4) -> None:
        """Сокета нет и срок повтора вышел — открыть; исключения наружу не выходят."""
        if self._opened:
            return
        if self._refused_at is not None and self._mono() - self._refused_at < PROBE_SOCK_RETRY_S:
            return
        # адрес интерфейса встаёт следом за ответом подъёма зонда: первый отказ — ещё не отказ
        failed = self._try(addr)
        if failed is not None:
            failed = self._try(addr)
        if failed is not None:
            self._refused_at = self._mono()
            if self._first("voter_sock"):
                log.warning("%s iface=%s err=%s", "voter_sock", self._name, err(failed))
            return
        self._opened, self._refused_at = True, None
        self._send_errs = self._recv_errs = 0
        self._told.discard("voter_sock")
        log.info("%s iface=%s", "voter_sock_open", self._name)

    def _try(self, addr: Addr4) -> BaseException | None:
        try:
            self._dgram.adopt(self._host.socket("quo_probe", addr))
        except Exception as e:                           # noqa: BLE001 — обычный отказ с повтором (адреса ещё нет)
            return e
        return None

    def send(self, data: bytes, to: tuple[Addr4, Port]) -> bool:
        """Ушла ли датаграмма из своего сокета; сокета нет — шов сам отвечает `False`."""
        try:
            sent = bool(self._dgram.send(data, to))
        except Exception as e:                           # noqa: BLE001 — не ушла: слепота, не пропуск
            if self._first("voter_send"):
                log.warning("%s iface=%s err=%s", "voter_send", self._name, err(e))
            self._send_errs += 1
            self._lost_if(self._send_errs)
            return False
        self._send_errs = 0
        if sent:
            self._told.discard("voter_send")
        return sent

    def drain(self) -> list[bytes]:
        """Ждущие датаграммы без ожидания, не больше `DRAIN_MAX`: остальное — следующему обороту."""
        out: list[bytes] = []
        if not self._opened:
            return out
        for _ in range(DRAIN_MAX):
            try:
                got = self._dgram.recv(0.0)
            except Exception as e:                       # noqa: BLE001 — прочитанное до сбоя не теряется
                if self._first("voter_recv"):
                    log.warning("%s iface=%s err=%s", "voter_recv", self._name, err(e))
                self._recv_errs += 1
                self._lost_if(self._recv_errs)
                break
            self._recv_errs = 0
            self._told.discard("voter_recv")
            if got is None:
                break
            out.append(got[0])
        return out

    def _lost_if(self, row: int) -> None:
        """Шов бросает раз за разом — дескриптор мёртв: закрыть и открыть заново по сроку повтора, не сразу —
        пересозданное пространство зондов встаёт не мгновенно."""
        if not self._opened or row < LOST_AFTER:
            return
        self.close()
        self._refused_at = self._mono()
        log.warning("%s iface=%s", "voter_sock_lost", self._name)

    def close(self) -> None:
        """Сокет закрыт, срока повтора нет: следующее открытие — сразу."""
        self._opened, self._refused_at = False, None
        self._send_errs = self._recv_errs = 0
        try:
            self._dgram.close()
        except Exception:                                # noqa: BLE001 — закрытие остальных сокетов не срывается
            pass

    def _first(self, code: str) -> bool:
        if code in self._told:
            return False
        self._told.add(code)
        return True


__all__ = ["LOST_AFTER", "ProbeSock"]
