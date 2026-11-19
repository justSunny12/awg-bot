"""tgvia.py — обход прямого канала к Telegram через резерв и перерезолв аплинка по записи сразу.

Обход — метка сокетам Bot API части бота (`link.gw_rsv_tg`): они уходят в линк к резерву, зона второго сервера
пересылает только их. Включить: раздел с флагом `tg`, аплинк молчит дольше `TG_STALE_S` (рукопожатия не было или оно
старше), а линк к резерву свежий (поднят и резерв на связи). Выключить: рукопожатие аплинка свежее и проба через аплинк
ответила `OFF_STREAK` раз подряд; во время обхода проба идёт раз в `TG_PROBE_S` ± 40 % — у аплинка без keepalive иначе
не было бы трафика. Рукопожатие аплинка читается живьём на каждой проверке (`gw.host.uplink_peer`), а не из фактов
такта монитора: такт идёт раз в минуты, и возраст рукопожатия в нём застыл. Аплинка нет — решать не по чему, обхода
нет; не узнать — ничего не решается. Сессию Bot API пересоздаёт бот по сигналу
`sig_gateway_tg_path{via}` (живые соединения остались бы на прежнем пути); сигнал — после того, как метка встала.
Пока обход включён, метка ставится заново раз в `ASSERT_EVERY_S` (юнит части бота после перезапуска — новый) и сразу,
как только интерфейс подключился к агенту снова (`channels.telegram.adapter().connects` сменился с прошлого такта:
бот перезапускается отдельно от агента, и правило метки с прежним юнитом устарело).

Перерезолв сразу: повод — `state{serving, move}` резерва с номером больше виденного (адрес второго сервера) и слово
возврата (адрес основы); адрес берётся у авторитетного сервера записи (`gw.host.uplink_follow(name, expect)`), не из
кэша резолвера. Повтор раз в `RERESOLVE_EVERY_S` ± 40 %, пока запись не дала адрес, не дольше `RERESOLVE_MAX_S`;
дальше — запасной путь `gw.host` по рукопожатию.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Final

from awgbot.agent.gw.host.model import Followed
from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.link.forward import thread_of
from awgbot.agent.gw.reserve.model import TG_CHECK_S, TG_PROBE_S, TG_STALE_S, TgVia as TgViaView
from awgbot.agent.gw.reserve.records import Reresolve, TgMark
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import wgconf
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Moment

ASSERT_EVERY_S: Final = 600
RERESOLVE_EVERY_S: Final = 20
RERESOLVE_MAX_S: Final = 600
OFF_STREAK: Final = 2
UPLINK_PROBE_S: Final = 2.0
RESOLVE_S: Final = 3.0
_DONE_SKIPS: Final = frozenset({"ip", "no_uplink", "name"})      # повод закрыт: перерезолву тут делать нечего


@dataclass
class _Mem:
    at: float | None = None                      # последняя проверка
    probe_at: float = 0.0                        # следующая проба аплинка
    streak: int = 0
    assert_at: float | None = None
    rr_key: tuple[str, int] | None = None        # повод перерезолва, который сейчас повторяется
    rr_since: float = 0.0
    rr_next: float = 0.0
    connects: int | None = None                  # сколько раз интерфейс подключался к агенту — на прошлом такте


class TgVia:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._m = _Mem()
        self._resolver: dict[str, str] = {}      # аплинк → ответивший резолвер (раскладка на ходу не меняется)

    def forget(self) -> None:
        self._m = _Mem()

    def withdraw(self, since: str) -> None:
        """Эпизод обхода кончился — ждущая заметка о нём неправда (в транзакции вызывающего)."""
        self._c.events.withdraw(thread_of(ev.evt_gateway_tg_via_reserve, {"since": since}))

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self, now: float) -> None:
        sec = self._c.store.section()
        if sec is None:
            self.forget()
            return
        self._reresolve_tick(now)
        m = self._m
        via = self._c.store.tgvia().on
        restarted = self._bot_restarted()
        if via and (m.assert_at is None or now - m.assert_at >= ASSERT_EVERY_S or restarted):
            m.assert_at = now
            # после перезапуска агента и после перезапуска одного бота (метка — сокетам его юнита, а правило с
            # прежним юнитом устарело) правило метки — заново
            self._mark(True)
        rsv = self._p.watch.rsv()
        if not sec.tg or (rsv is not None and not rsv.conf):
            if via:
                self._off("no_flag")
            return
        if rsv is None:
            return                                       # линк не прочитан: «не узнать» — не «линка нет»
        if m.at is not None and now - m.at < TG_CHECK_S:
            return
        m.at = now
        try:
            up = self._c.gwhost.uplink_peer()                # живьём: факт такта монитора застыл на минуты
        except (HostRefused, ApiError) as e:
            log.info("обход: аплинк не прочитан: %s", e)
            return
        if up is None:
            if via:
                self._off("no_uplink")
            return
        # «не узнать» (отказ выше) и «интерфейса нет» — не мёртв: разовый сбой чтения не решает за аплинк
        stale = up.handshake == "never" or (up.handshake in ("fresh", "stale") and (up.age is None
                                                                                   or up.age >= TG_STALE_S))
        if not via:
            if stale and rsv.up and self._p.watch.seen()[0] == "ok":
                self._on(now)
            return
        if now >= m.probe_at:
            m.probe_at = now + self._c.jitter(TG_PROBE_S)
            ok = (not stale) and self._probe(up.iface)
            m.streak = m.streak + 1 if ok else 0
            if m.streak >= OFF_STREAK:
                self._off("uplink_back")

    def _bot_restarted(self) -> bool:
        """Интерфейс подключился к агенту снова с прошлого такта (счёт подключений `channels.telegram` сменился) —
        бот перезапущен отдельно от агента. Не прочитать — не повод."""
        try:
            got = int(self._c.telegram.adapter().connects)
        except (HostRefused, ApiError) as e:
            log.info("обход: адаптер Telegram не прочитан: %s", e)
            return False
        before, self._m.connects = self._m.connects, got
        return before is not None and got != before

    # ── переключения ─────────────────────────────────────────────────────────
    def _on(self, now: float) -> None:
        since = self._c.moment()
        with self._c.store.tx():
            sec = self._c.store.section()
            if sec is None:
                return
            # событие — в той же транзакции, что отметка: доставку и повтор (бот ходит по аплинку, который сейчас
            # молчит) держит очередь; нить — этот эпизод: его конец снимает ждущую заметку
            fields: dict[str, object] = {"server": sec.name, "since": since}
            if sec.peer_name:
                fields["reserve"] = sec.peer_name
            self._c.events.emit(ev.evt_gateway_tg_via_reserve, "", fields)
            self._c.store.tgvia_put(TgMark(True, since))
        self._m.probe_at, self._m.streak, self._m.assert_at = now + self._c.jitter(TG_PROBE_S), 0, now
        log.warning("обход: аплинк молчит с %s, Telegram — через линк к резерву", since)
        if self._mark(True):
            self._c.events.signal(ev.sig_gateway_tg_path, {"via": True})

    def _off(self, why: str) -> None:
        with self._c.store.tx():
            mark = self._c.store.tgvia()
            if mark.since:
                self.withdraw(mark.since)
            self._c.store.tgvia_put(TgMark(False, ""))
        self._m.streak = 0
        log.info("обход: %s — Telegram через аплинк", why)
        self._mark(False)
        self._c.events.signal(ev.sig_gateway_tg_path, {"via": False})

    def _mark(self, on: bool) -> bool:
        try:
            ran = self._c.host.rsv_tg(on)
        except HostRefused as e:
            log.warning("обход: метка Bot API не %s: %s", "поставлена" if on else "снята", e)
            return False
        if ran.end != "ok":
            log.warning("обход: метка Bot API не %s: %s %s", "поставлена" if on else "снята", ran.why or ran.end,
                        ran.text)
            return False
        if "tg_block_dropped" in ran.warns:
            log.warning("обход: блок правил метки не принят — обход снят")
        return True

    # ── проба аплинка ────────────────────────────────────────────────────────
    def _probe(self, iface: str) -> bool:
        """DNS-запрос к резолверу сервера через аплинк — любой ответ: аплинк жив. Конфиг аплинка DNS обычно не несёт,
        а адрес сервера в подсети пользователей зависит от раскладки: `DNS =` конфига, если вписан руками; .1; .0.
        Ответивший адрес запоминается — дальше спрашивается только он."""
        cands = self._resolvers()
        known = self._resolver.get(iface, "")
        if known in cands:
            return self._c.net.uplink_dns(IfName(iface), known, UPLINK_PROBE_S)
        for resolver in cands:
            if self._c.net.uplink_dns(IfName(iface), resolver, UPLINK_PROBE_S):
                self._resolver[iface] = resolver
                return True
        return False

    def _resolvers(self) -> list[str]:
        out: list[str] = []
        try:
            up = self._c.gwhost.uplink_conf()
            dns = wgconf.parse(up.conf).get("Interface", "DNS") if up is not None else ""
            first = dns.split(",", 1)[0].strip()
            if first:
                out.append(str(ipaddress.IPv4Address(first)))
        except (HostRefused, ApiError, wgconf.WgConfError, ValueError):
            pass
        try:
            subnet = self._c.gwhost.env().client_subnet
            net = ipaddress.IPv4Network(str(subnet), strict=False) if subnet else None
        except (HostRefused, ApiError, ValueError):
            net = None
        if net is not None and net.num_addresses >= 4:
            for host in (net.network_address + 1, net.network_address):   # новая раскладка, прежняя
                if str(host) not in out:
                    out.append(str(host))
        return out

    # ── перерезолв сразу ─────────────────────────────────────────────────────
    def _reresolve_tick(self, now: float) -> None:
        pending = self._c.store.progress().reresolve
        if pending is None:
            return
        m = self._m
        key = (pending.why, pending.move)
        if m.rr_key != key:
            m.rr_key, m.rr_since, m.rr_next = key, now, now
        if now - m.rr_since > RERESOLVE_MAX_S:
            self._done(pending)
            log.info("аплинк: перерезолв по записи (%s, номер %s) не удался за %d с — запасной путь по рукопожатию",
                     key[0], key[1], RERESOLVE_MAX_S)
            return
        if now < m.rr_next:
            return
        m.rr_next = now + self._c.jitter(RERESOLVE_EVERY_S)
        ip = pending.expect
        try:
            ip = str(ipaddress.IPv4Address(ip))
        except ValueError:
            ip = self._c.net.resolve4(pending.expect, RESOLVE_S)
        if not ip:
            return
        try:
            got: Followed = self._c.gwhost.uplink_follow(pending.name[:253], Addr4(ip))
        except (HostRefused, ApiError) as e:
            log.info("аплинк: перерезолв по записи не выполнен: %s", e)
            return
        if got.state in ("set", "same", "fresh") or got.why in _DONE_SKIPS:
            self._done(pending)

    def _done(self, pending: Reresolve) -> None:
        with self._c.store.tx():
            if self._c.store.section() is None:
                return
            pr = self._c.store.progress()
            cur = pr.reresolve
            if cur is not None and (cur.why, cur.move) == (pending.why, pending.move):
                pr.reresolve = None
                self._c.store.progress_put(pr)

    # ── что видно наружу ─────────────────────────────────────────────────────
    def view(self) -> TgViaView | None:
        """Обход для панели; пары нет — `None`. `uplink_ip` — Endpoint аплинка записан адресом (за переездом не
        пойдёт)."""
        if self._c.store.section() is None:
            return None
        mark = self._c.store.tgvia()
        uplink_ip: Addr4 | None = None
        try:
            up = self._c.gwhost.uplink()
            if up.endpoint_is_ip and up.endpoint:
                uplink_ip = Addr4(str(ipaddress.IPv4Address(up.endpoint)))
        except (HostRefused, ApiError, ValueError):
            uplink_ip = None
        return TgViaView(on=mark.on, since=Moment(mark.since) if mark.on and mark.since else None, uplink_ip=uplink_ip)


__all__ = ["TgVia"]
