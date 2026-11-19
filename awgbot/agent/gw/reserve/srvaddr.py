"""srvaddr.py — сервер AWG сменил адрес: шлюз идёт за ним по подсказке резерва (`addr{ip}` гостевого канала).

Линк слота и зонд кворума смотрят на адрес сервера из документа, а документ едет внутри линка: сменил сервер адрес —
линк мёртв, и новый адрес документом не дойдёт. Слово резерва — подсказка, а не команда:
- пока свой сервер виден (рукопожатие линка не старше `FRESH_S` или зонд к нему «вижу»), подсказка не делает ничего;
- иначе — проба до `PROBE_S`: адрес ставится пиру линка в ядре (порт — тот, что в ядре: порт линка с адресом не
  меняется) и подставляется в конфиг зонда к серверу. Конфиги не правятся: их пишет только документ сервера, а
  отпечаток стоящего считается вместе с `Endpoint` — шлюз, записавший адрес сам, получил бы прежний текст и вернул бы
  линк на мёртвый адрес, по кругу;
- рукопожатие линка не раньше начала пробы — адрес выучен (ключи сервера доказали, что это он); нет за срок — линк на
  прежний адрес ядра, зонд — на текст документа; событий нет, строка журнала;
- пределы на случай захваченного резерва: тот же адрес — не раньше `RETRY_S`, разных адресов за час — не больше
  `HOUR_MAX`, вторая проба не начинается, пока идёт первая; пропуски — кодами строкой журнала раз до следующей пробы.

Выученный адрес живёт в памяти `LEARNED_S`: за это время сервер получает снимок с адресом пира линка и присылает
документ с ним. Снимок уходит сразу: подтверждение адреса пишет отметку момента (`progress.addr_learned_at`, сам адрес
на диск не идёт), а коммит записи модуля будит такт снимка `gw.mon.push`. До тех пор линк, поднятый из конфига заново, снова стоит на прежнем адресе — раз в `REASSERT_S`
выученный ставится в ядро снова, если линк опять молчит. На диск память не пишется: перезагрузку шлюза закрывает
следующее `addr` первым словом сессии. Зонд держится на выученном адресе, только если ответил за срок пробы.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from awgbot.agent.gw.host.model import LinkPeer
from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.kernel.host import HostRefused
from awgbot.common import srvaddr as rule
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Port

LEARNED_S: Final = 900                           # выученный адрес помнится столько: документ успевает его записать
REASSERT_S: Final = 60                           # как часто смотреть, не вернулся ли линк на прежний адрес
SKIPPED_MAX: Final = 16

SkipWhy = str      # form, busy, unknown, seen, same, recent, many, port, set


@dataclass
class _Probe:
    ip: str
    port: int
    before: tuple[str, int] | None               # что стояло в ядре до пробы
    start: datetime                              # начало по часам ядра — с ним сравнивается рукопожатие
    at: float                                    # начало по монотонным часам — от него срок


@dataclass
class _Learned:
    ip: str
    port: int
    until: float
    probe_due: float                             # до этого момента зонд ещё может ответить
    probe: bool | None = None                    # держать ли зонд на адресе: ещё не решено / да / нет
    checked: float = 0.0


class SrvAddr:
    """Память и правило пробы адреса: одна на процесс. Слово резерва и такт идут из разных потоков, зонды читают
    подстановку из третьего — под замком; взгляд голосующего читается до замка (у голосующего свой замок)."""

    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._lock: Final = threading.Lock()
        self._probe: _Probe | None = None
        self._learned: _Learned | None = None
        self._tried: dict[str, float] = {}       # адрес → начало последней пробы (монотонные часы)
        self._skipped: set[tuple[str, str]] = set()

    def _peer(self) -> LinkPeer | None:
        try:
            return self._c.gwhost.link_peer()
        except (HostRefused, ApiError) as e:
            log.info("подсказка адреса: пир линка не прочитан: %s", e)
            return None

    def _put(self, addr: str, port: int) -> bool:
        try:
            return bool(self._c.gwhost.link_peer_put(Addr4(addr), Port(int(port))))
        except (HostRefused, ApiError) as e:
            log.info("подсказка адреса: адрес пира линка не поставлен: %s", e)
            return False

    def _fresh(self, peer: LinkPeer) -> bool:
        if peer.handshake is None:
            return False
        age = self._c.age(peer.handshake)
        return age is not None and 0 <= age <= rule.FRESH_S

    # ── слово резерва ────────────────────────────────────────────────────────
    def hint(self, ip: object) -> str:
        """`addr{ip}`: `probe` — проба начата, `skip:<код>` — подсказка пропущена."""
        addr = rule.unicast(ip)
        if not addr:
            return self._skip("form", str(ip)[:40])
        seen = self._p.voters.server_seen()
        with self._lock:
            if self._probe is not None:
                return self._skip("busy", addr)
            peer = self._peer()
            if peer is None:
                return self._skip("unknown", addr)
            now = self._c.mono()
            if self._fresh(peer) or seen:
                return self._skip("seen", addr)
            if peer.addr == addr:
                return self._skip("same", addr)
            self._tried = {a: at for a, at in self._tried.items() if now - at < rule.HOUR_S}
            last = self._tried.get(addr)
            if last is not None and now - last < rule.RETRY_S:
                return self._skip("recent", addr)
            if addr not in self._tried and len(self._tried) >= rule.HOUR_MAX:
                return self._skip("many", addr)
            if not peer.port:
                return self._skip("port", addr)           # ядро адреса пира не знает — порт взять неоткуда
            start = self._c.now().replace(microsecond=0)
            if not self._put(addr, int(peer.port)):
                return self._skip("set", addr)            # в ядро не встало — рукопожатий туда не было, это не проба
            self._tried[addr] = now
            self._skipped.clear()
            before = (str(peer.addr), int(peer.port)) if peer.addr else None
            self._probe = _Probe(addr, int(peer.port), before, start, now)
            log.info("подсказка резерва: сервер AWG на %s — пробую линк и зонд", addr)
            return "probe"

    def _skip(self, why: SkipWhy, addr: str) -> str:
        if (why, addr) not in self._skipped and len(self._skipped) < SKIPPED_MAX:
            self._skipped.add((why, addr))
            log.info("подсказка резерва пропущена: %s (%s)", why, addr)
        return f"skip:{why}"

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт резерва: итог пробы и выученный адрес."""
        seen = self._p.voters.server_seen()
        with self._lock:
            now = self._c.mono()
            if self._probe is None:
                self._learned_step(now, seen)
                return
            learned = self._probe_step(self._probe, now)
        if learned:
            self._mark_learned()                         # запись — после замка части: у транзакции свой замок

    def _mark_learned(self) -> None:
        """Отметка момента выученного адреса — коммит модуля будит снимок серверу (поле `srv_ep`)."""
        with self._c.store.tx():
            if self._c.store.section() is None:
                return
            pr = self._c.store.progress()
            pr.addr_learned_at = self._c.moment()
            self._c.store.progress_put(pr)

    def _probe_step(self, p: _Probe, now: float) -> bool:
        """Итог пробы; ответ — подтверждён ли адрес сейчас."""
        peer = self._peer()
        if peer is not None and peer.handshake is not None:
            try:
                fresh = self._c.clock.parse(peer.handshake) >= p.start
            except ValueError:
                fresh = False
            if fresh:
                self._probe = None
                self._learned = _Learned(p.ip, p.port, until=now + LEARNED_S, probe_due=p.at + rule.PROBE_S)
                log.info("адрес %s подтверждён рукопожатием линка", p.ip)
                return True
        if now - p.at < rule.PROBE_S:
            return False
        self._probe = None
        back = p.before is not None and self._put(*p.before)
        log.warning("рукопожатия с %s за %d с нет — линк %s", p.ip, rule.PROBE_S,
                    f"возвращён на {p.before[0]}" if back and p.before else "на прежний адрес не возвращён")
        return False

    def _learned_step(self, now: float, seen: bool) -> None:
        lr = self._learned
        if lr is None:
            return
        if now >= lr.until:
            self._learned = None
            return
        if lr.probe is None:
            if seen:
                lr.probe = True
            elif now >= lr.probe_due:
                lr.probe = False
                log.info("зонд к серверу AWG на %s за %d с не ответил — зонд снова на адресе документа", lr.ip,
                         rule.PROBE_S)
        if now - lr.checked < REASSERT_S:
            return
        lr.checked = now
        peer = self._peer()
        if peer is None or self._fresh(peer) or peer.addr == lr.ip:
            return
        if self._put(lr.ip, lr.port):
            log.info("линк поднят из конфига на прежний адрес — подтверждённый %s поставлен снова", lr.ip)

    # ── подстановка зонду ────────────────────────────────────────────────────
    def probe_conf(self, conf: str) -> str:
        """Конфиг зонда к серверу: на пробе и на выученном адресе, где зонд ответил, — с этим адресом в `Endpoint`;
        иначе — текст документа как есть."""
        with self._lock:
            p, lr = self._probe, self._learned
            ip = p.ip if p is not None else (lr.ip if lr is not None and lr.probe is not False
                                             and self._c.mono() < lr.until else "")
        return rule.with_host(conf, ip) if ip else conf


__all__ = ["LEARNED_S", "REASSERT_S", "SrvAddr"]
