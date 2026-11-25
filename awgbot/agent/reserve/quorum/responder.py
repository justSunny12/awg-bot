"""responder.py — ответчик кворума стороны сервера: сокет на втором адресе интерфейса AWG и одна проба за оборот.

План ответчика (своя линия, включён ли кворум, порт, основной интерфейс) перечитывается не чаще `PLAN_S`; сорвавшееся
чтение плана ничего не меняет: «не узнать» — не «ответчик не нужен». Сокет открывает служба хоста; отказ — повтор не
чаще `RESP_SOCK_RETRY_S`. Сокет привязан к интерфейсу по индексу, поэтому пересозданный интерфейс (индекс сменился)
требует нового сокета — прежний проб не слышит.

Проба считается, только когда её линия — линия открытого сокета, а узел — тот, чей адрес источника: подписи поверх
туннеля нет, узел подтверждает адрес зонда. Счёт и ответ — у машины лидера (`LeadDoor.probe_in`).

Проба с адреса не того узла в счёт не идёт и называется в журнале раз на пару (узел, адрес); сам адрес пишется,
только когда он из блока зондов: иной источник — адрес туннеля пользователя, в журнале вместо него слово `foreign`.

Оборот идёт в одном потоке; `close` вправе звать другой. Память — под коротким замком, соседи и шов — вне его.
Поэтому `close` снимает память дважды, до закрытия шва и после него: оборот, открывший сокет в промежутке, не
остаётся с отметкой открытого сокета при пустом шве.
Строки журнала — кодами, раз на эпизод: при первом сбое шага и снова только после его удачи.

Ответчик клона у гостевого экземпляра — то же тело со швом `opener` (`sock_model.RespOpen`): службы хоста с сокетами
у гостя нет, сокет он открывает сам на втором адресе клона линии, без привязки к интерфейсу. Основной интерфейс и его
индекс при этом не спрашиваются, проверки «интерфейс пересоздан» нет; сроки, строки журнала и разбор пробы — те же.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, NamedTuple

from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.probe_peers import err, main_iface
from awgbot.agent.reserve.quorum.sock_model import (PLAN_S, RESP_SOCK_RETRY_S, SRC_TOLD_MAX, IfIndex, LeadDoor,
                                                    RespOpen)
from awgbot.agent.wire.quorum.addrs import is_probe, node_of_addr, responder_addr
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.agent.wire.quorum.probe import Probe
from awgbot.proto.types import Addr4, Fd, IfName, Port

log = logging.getLogger("awgbot.agent.reserve")


class _Want(NamedTuple):
    """Какой сокет ответчика нужен: линия, её адрес ответчика, порт, основной интерфейс (сокет открывается своим
    швом — интерфейса нет)."""
    l: Side
    addr: Addr4
    port: Port
    iface: IfName | None


class Responder:
    def __init__(self, lead: LeadDoor, host: QuorumHost | None, peers: peers_api.Api | None,
                 net: Callable[[], Dgram], mono: Callable[[], float], ifindex: IfIndex, *,
                 opener: RespOpen | None = None) -> None:
        if opener is None and (host is None or peers is None):
            raise ValueError("responder")                # без своего шва сокет открывает только служба хоста
        self._lead: Final = lead
        self._host: Final = host
        self._peers: Final = peers
        self._opener: Final = opener
        self._mono: Final = mono
        self._ifindex: Final = ifindex
        self._dgram: Final = net()                       # один объект шва на сокет ответчика
        self._lock: Final = threading.Lock()
        self._want: _Want | None = None
        self._open: _Want | None = None                  # по какому желаемому открыт сокет; сокета нет — `None`
        self._index = 0                                  # индекс интерфейса при открытии; 0 — не узнать
        self._plan_at: float | None = None
        self._refused_at: float | None = None
        self._closes = 0                                 # счётчик `close`: открытие, начатое до него, не в счёт
        self._stale = False                              # в шве мог остаться сокет, открытый поверх `close`
        self._told: set[str] = set()                     # коды шагов, чей сбой уже назван
        self._src_told: set[tuple[str, str]] = set()

    # ── оборот ───────────────────────────────────────────────────────────────
    def turn(self, timeout: float) -> None:
        """План и сокет, затем не больше одной датаграммы: проба — машине лидера, ответ — её источнику. Исключение
        приёма уходит вызывающему."""
        self._plan()
        self._socket()
        got = self._dgram.recv(timeout)
        if got is None:
            return
        data, (ip, port) = got
        p = Probe.parse(data)
        if p is None:
            return
        with self._lock:
            opened = self._open
        if opened is None or p.l != opened.l:
            return
        if node_of_addr(opened.l, str(ip)) != p.n:
            if self._src_first(p.n, str(ip)):
                # адрес вне блока зондов — адрес туннеля пользователя: в журнал он не идёт
                log.warning("%s node=%s src=%s", "resp_src", p.n, ip if is_probe(str(ip)) else "foreign")
            return
        try:
            reply = self._lead.probe_in(p)
        except Exception as e:                           # noqa: BLE001 — отказ базы или писателя роли: ответа нет
            if self._first("resp_probe"):
                log.warning("%s err=%s", "resp_probe", err(e))
            return
        self._good("resp_probe")
        if reply is None:
            return
        try:
            sent = self._dgram.send(reply.encode(), (ip, port))
        except Exception as e:                           # noqa: BLE001
            sent, why = False, err(e)
        else:
            why = "unsent"
        if sent:
            self._good("resp_send")
        elif self._first("resp_send"):
            log.warning("%s err=%s", "resp_send", why)

    def close(self) -> None:
        """Сокет закрыт; следующий оборот перечитывает план и открывает сразу."""
        with self._lock:
            self._forget()
        self._dgram.close()
        # оборот другого потока мог открыть сокет между снятием памяти и закрытием шва — тогда шов закрыл уже новый
        # сокет, а отметка открытого осталась. Второе снятие: открытие, не успевшее отметиться, увидит новый счётчик
        # и закроет само; успевшее — открыто ли оно до закрытия шва или после, не узнать: шов чистит следующий оборот
        with self._lock:
            if self._open is not None:
                self._stale = True
            self._forget()

    def _forget(self) -> None:
        """Под замком: сокета нет, срока повтора и срока плана нет; открытие, начатое раньше, больше не в счёт."""
        self._closes += 1
        self._open, self._index = None, 0
        self._refused_at = None
        self._plan_at = None

    # ── шаги ─────────────────────────────────────────────────────────────────
    def _plan(self) -> None:
        now = self._mono()
        with self._lock:
            if self._plan_at is not None and now - self._plan_at < PLAN_S:
                return
            self._plan_at = now
            closes = self._closes
        try:
            want = self._wanted()
        except Exception as e:                           # noqa: BLE001 — не узнать: желаемое и сокет прежние
            if self._first("resp_plan"):
                log.warning("%s err=%s", "resp_plan", err(e))
            return
        self._good("resp_plan")
        with self._lock:
            if want != self._want:
                # новое желаемое пробуется сразу, и его отказ — новый эпизод
                self._want = want
                self._refused_at = None
                self._told.discard("resp_sock")
            opened, index = self._open, self._index
        if want is None or opened != want or want.iface is None:
            return                                       # сокету без интерфейса его пересоздание не вредит
        i = self._index_of(want.iface)
        if i == 0 or i == index:
            return                                       # интерфейса сейчас нет — ждать; индекс прежний — сокет годен
        self._dgram.close()
        with self._lock:
            if self._closes == closes:
                self._open, self._index, self._refused_at = None, 0, None
        log.info("%s iface=%s", "resp_reopen", want.iface)

    def _wanted(self) -> _Want | None:
        """Желаемый сокет по плану; сорвавшееся чтение уходит исключением — «не узнать»."""
        st = self._lead.st_part()
        if self._opener is not None:
            if st is None or not st.active:
                return None
            return _Want(st.l, responder_addr(st.l, clone=True), Port(st.port), None)
        peers = self._peers
        if peers is None:
            raise ValueError("responder")
        iface = main_iface(peers)
        if st is None or not st.active or iface is None:
            return None
        return _Want(st.l, responder_addr(st.l), Port(st.port), iface)

    def _fd(self, want: _Want) -> Fd:
        if self._opener is not None:
            return self._opener(want.addr, want.port)
        if self._host is None or want.iface is None:
            raise ValueError("responder")
        return self._host.socket("quo_responder", want.addr, want.port, want.iface)

    def _socket(self) -> None:
        with self._lock:
            want, opened, refused, closes = self._want, self._open, self._refused_at, self._closes
            stale, self._stale = self._stale, False
        if stale:
            self._dgram.close()                          # сокет, открытый поверх закрытия из другого потока
        if opened is not None and opened != want:
            self._dgram.close()
            with self._lock:
                if self._closes == closes:
                    self._open, self._index, self._refused_at = None, 0, None
            log.info("%s l=%s", "resp_closed", opened.l)
            opened, refused = None, None
        if want is None or opened is not None:
            return
        if refused is not None and self._mono() - refused < RESP_SOCK_RETRY_S:
            return
        try:
            fd = self._fd(want)
            self._dgram.adopt(fd)
        except Exception as e:                           # noqa: BLE001 — обычный отказ с повтором (адреса ещё нет)
            at = self._mono()
            with self._lock:
                if self._closes == closes:
                    self._refused_at = at
            if self._first("resp_sock"):
                log.warning("%s err=%s", "resp_sock", err(e))
            return
        index = self._index_of(want.iface) if want.iface is not None else 0
        with self._lock:
            live = self._closes == closes
            if live:
                self._open, self._index, self._refused_at = want, index, None
                self._told.discard("resp_sock")
        if not live:
            self._dgram.close()                          # закрыли из другого потока, пока сокет открывался
            return
        log.info("%s l=%s port=%s iface=%s", "resp_open", want.l, want.port,
                 want.iface if want.iface is not None else "-")

    # ── память ───────────────────────────────────────────────────────────────
    def _index_of(self, iface: IfName) -> int:
        try:
            return int(self._ifindex(iface))
        except Exception:                                # noqa: BLE001 — не узнать: как «интерфейса сейчас нет»
            return 0

    def _first(self, code: str) -> bool:
        with self._lock:
            if code in self._told:
                return False
            self._told.add(code)
            return True

    def _good(self, code: str) -> None:
        with self._lock:
            self._told.discard(code)

    def _src_first(self, node: str, ip: str) -> bool:
        pair = (node, ip)
        with self._lock:
            if pair in self._src_told:
                return False
            if len(self._src_told) >= SRC_TOLD_MAX:
                self._src_told.clear()
            self._src_told.add(pair)
            return True


__all__ = ["Responder"]
