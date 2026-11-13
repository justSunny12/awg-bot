"""
srvaddr.py — часть пакета reserve агента (см. __init__): сервер AWG сменил адрес — шлюз идёт
за ним по подсказке резерва.

Линк слота и зонд кворума шлюза смотрят на адрес сервера из документа конфигурации, а
документ едет внутри линка: сменил сервер адрес — линк мёртв, и новый адрес документом не
дойдёт. Второй сервер пары видит новый адрес по линку пары и называет его шлюзу гостевым
каналом (`addr{ip}`). Слово — подсказка, а не команда:

- пока свой сервер виден (рукопожатие линка свежее или зонд к нему отвечает), подсказка не
  делает ничего: своему рукопожатию шлюз верит больше, чем слову резерва;
- иначе — проба до `PROBE_S`: адрес ставится пиру линка в ядре (порт — прежний, тот, что у
  адреса пира в ядре: порт линка с адресом не меняется) и подставляется в конфиг зонда к серверу. Конфиги не правятся: их пишет только
  документ сервера, а отпечаток стоящего считается вместе с `Endpoint` — шлюз, записавший
  адрес сам, получил бы прежний текст и вернул бы линк на мёртвый адрес, по кругу;
- рукопожатие линка стало новее начала пробы — адрес выучен: ключи сервера доказали, что
  это он. Нет за срок — линк возвращается на адрес, который стоял в ядре до пробы, зонд — на
  текст документа; событий нет, строка журнала;
- пределы на случай захваченного резерва: один адрес — не чаще раза в `RETRY_S`, разных
  адресов за час — не больше `HOUR_MAX`, вторая проба не начинается, пока идёт первая.

Выученный адрес живёт в памяти `LEARNED_S`: за это время сервер получает снимок с полем
`srv_ep` и присылает документ, где адрес уже в конфигах. До тех пор линк, поднятый из
конфига заново (перевыставление обвязки, применение документа), снова стоит на прежнем
адресе — такт раз в `REASSERT_S` ставит выученный в ядро, если линк опять молчит. На диск
память не пишется: перезагрузку шлюза закрывает следующее `addr` первым словом сессии.
Зонд держится на выученном адресе, только если ответил за срок пробы: у него свой порт, и
линк мог подтвердиться, а зонд — нет.

Поле снимка `srv_ep` — адрес пира линка в ядре при свежем рукопожатии: факт, по которому
сервер пишет адрес в документ этого слота, а не запись о пробе.

Хост — портом `Host` (ядро линка, взгляд зонда). Сторона резерва на шлюзе
собирает его над своей обвязкой (`LinkHost` над портом `Guard`) и держит правило полем.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Final, Protocol

from awgbot.agent.gw._kit import log
from awgbot.agent.gw.reserve._ports import Ports
from awgbot.common import config
from awgbot.common import srvaddr as rule

LEARNED_S: Final = 900            # выученный адрес помнится столько: документ сервера успевает записать его в конфиг
REASSERT_S: Final = 60            # как часто смотреть, не вернулся ли линк на прежний адрес


@dataclass(frozen=True)
class LinkPeer:
    """Пир линка слота со слов ядра."""
    pub: str
    endpoint: str                 # «адрес:порт»; ядро адреса не знает — пусто
    handshake: int | None         # момент последнего рукопожатия, секунды эпохи; не было — нет


class Host(Protocol):
    """Что правилу нужно от хоста шлюза."""

    def link_peer(self) -> LinkPeer | None:
        """Пир линка слота в ядре; `None` — не узнать (служба хоста не ответила, интерфейса
        нет, пиров не один): «не узнать» не значит «сервер не виден»."""

    def link_endpoint(self, pub: str, endpoint: str) -> bool:
        """Адрес второй стороны пира — в ядро живого линка; ответ — применилось ли."""

    def server_seen(self) -> bool:
        """Зонд кворума к серверу AWG отвечает (взгляд голосующего — «вижу»)."""


class Side(Protocol):
    """Что порту хоста нужно от стороны резерва на шлюзе: её обвязка и взгляд её зонда."""

    @property
    def p(self) -> Ports: ...

    def quorum_own_view(self) -> tuple[str, str]: ...


class LinkHost:
    """Порт `Host` над стороной резерва на шлюзе: пир линка слота — со слов ядра через её обвязку
    (ключ, адрес второй стороны, рукопожатие — одним чтением), взгляд зонда — у её голосующего.
    Обвязку берёт в момент вызова, а не при сборке."""

    def __init__(self, side: Side) -> None:
        self._side: Final = side

    def link_peer(self) -> LinkPeer | None:
        got = self._side.p.guard.peer_state(config.GW_LINK_IF)
        return None if got is None else LinkPeer(*got)

    def link_endpoint(self, pub: str, endpoint: str) -> bool:
        return bool(self._side.p.guard.set_peer_endpoint(config.GW_LINK_IF, pub, endpoint))

    def server_seen(self) -> bool:
        return self._side.quorum_own_view()[0] == "see"


@dataclass
class _Probe:
    ip: str
    pub: str
    endpoint: str                 # что поставлено в ядро
    before: str                   # что стояло в ядре до пробы
    wall: float                   # начало по часам стены — с ним сравнивается рукопожатие
    at: float                     # начало по монотонным часам — от него срок


@dataclass
class _Learned:
    ip: str
    endpoint: str
    until: float
    probe_due: float              # до этого момента зонд ещё может ответить
    probe: bool | None = None     # держать ли зонд на адресе: ещё не решено / да / нет
    checked: float = 0.0


class SrvAddr:
    """Память и правило пробы адреса: одна на процесс агента шлюза. Слово резерва и такт идут из
    разных потоков, зонды читают подстановку из третьего — под замком."""

    def __init__(self, host: Host, *, wall: Callable[[], float] = time.time,
                 mono: Callable[[], float] = time.monotonic) -> None:
        self._host: Final = host
        self._wall: Final = wall
        self._mono: Final = mono
        self._lock: Final = threading.Lock()
        self._probe: _Probe | None = None
        self._learned: _Learned | None = None
        self._tried: dict[str, float] = {}       # адрес → начало последней пробы (монотонные часы)
        self._skipped: Final[set[tuple[str, str]]] = set()   # (причина, адрес) — строка журнала раз до следующей пробы

    # ── слово резерва ────────────────────────────────────────────────────────
    def hint(self, ip: object) -> str:
        """`addr{ip}` резерва: `probe` — проба начата, `skip:<почему>` — подсказка пропущена."""
        addr = rule.unicast(ip)
        if not addr:
            return self._skip("form", str(ip)[:40])
        with self._lock:
            if self._probe is not None:
                return self._skip("busy", addr)
            peer = self._host.link_peer()
            if peer is None:
                return self._skip("unknown", addr)
            wall, now = self._wall(), self._mono()
            if _fresh(peer, wall) or self._host.server_seen():
                return self._skip("seen", addr)
            host, port = rule.split(peer.endpoint)
            if host == addr:
                return self._skip("same", addr)
            self._tried = {a: at for a, at in self._tried.items() if now - at < rule.HOUR_S}
            last = self._tried.get(addr)
            if last is not None and now - last < rule.RETRY_S:
                return self._skip("recent", addr)
            if addr not in self._tried and len(self._tried) >= rule.HOUR_MAX:
                return self._skip("many", addr)
            if not port:
                return self._skip("port", addr)           # ядро адреса пира не знает — порт взять неоткуда
            endpoint = f"{addr}:{port}"
            if not self._host.link_endpoint(peer.pub, endpoint):
                return self._skip("set", addr)            # в ядро не встало — рукопожатий туда не было, это не проба
            self._tried[addr] = now
            self._skipped.clear()
            self._probe = _Probe(addr, peer.pub, endpoint, peer.endpoint, wall, now)
            log.info("подсказка резерва: сервер AWG на %s — пробую линк и зонд", addr)
            return "probe"

    def _skip(self, why: str, addr: str) -> str:
        if (why, addr) not in self._skipped and len(self._skipped) < 16:
            self._skipped.add((why, addr))
            log.info("подсказка резерва пропущена: %s (%s)", _WHY.get(why, why), addr)
        return f"skip:{why}"

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> list[tuple[str, ...]]:
        """Такт наблюдателя резерва (5 с): итог пробы и выученный адрес. Действия — как у
        наблюдателя: `("push",)` — снимок серверу сейчас (адрес подтверждён)."""
        with self._lock:
            now = self._mono()
            if self._probe is not None:
                return self._probe_step(self._probe, now)
            self._learned_step(now)
            return []

    def _probe_step(self, p: _Probe, now: float) -> list[tuple[str, ...]]:
        peer = self._host.link_peer()
        # прежнее рукопожатие старше порога свежести (иначе проба не началась бы): любое не раньше
        # секунды начала — уже по новому адресу
        if peer is not None and peer.handshake is not None and int(peer.handshake) >= int(p.wall):
            self._probe = None
            self._learned = _Learned(p.ip, p.endpoint, until=now + LEARNED_S, probe_due=p.at + rule.PROBE_S)
            log.info("адрес %s подтверждён рукопожатием линка", p.ip)
            return [("push",)]
        if now - p.at < rule.PROBE_S:
            return []
        self._probe = None
        back = bool(p.before) and self._host.link_endpoint(p.pub, p.before)
        log.warning("рукопожатия с %s за %d с нет — линк %s", p.ip, rule.PROBE_S,
                    f"возвращён на {rule.split(p.before)[0]}" if back else "на прежний адрес не возвращён")
        return []

    def _learned_step(self, now: float) -> None:
        l = self._learned
        if l is None:
            return
        if now >= l.until:
            self._learned = None
            return
        if l.probe is None:
            if self._host.server_seen():
                l.probe = True
            elif now >= l.probe_due:
                l.probe = False
                log.info("зонд к серверу AWG на %s за %d с не ответил — зонд снова на адресе документа",
                         l.ip, rule.PROBE_S)
        if now - l.checked < REASSERT_S:
            return
        l.checked = now
        peer = self._host.link_peer()
        if peer is None or _fresh(peer, self._wall()) or rule.split(peer.endpoint)[0] == l.ip:
            return
        if self._host.link_endpoint(peer.pub, l.endpoint):
            log.info("линк поднят из конфига на прежний адрес — подтверждённый %s поставлен снова", l.ip)

    # ── что видно соседям ────────────────────────────────────────────────────
    def probe_conf(self, conf: str) -> str:
        """Конфиг зонда к серверу AWG: на пробе и на выученном адресе, где зонд ответил, — с этим
        адресом в `Endpoint`; иначе — текст документа как есть."""
        with self._lock:
            p, l = self._probe, self._learned
            ip = p.ip if p is not None else (l.ip if l is not None and l.probe is not False
                                             and self._mono() < l.until else "")
        return rule.with_host(conf, ip) if ip else conf

    def seen(self) -> str:
        """Поле снимка `srv_ep`: адрес, на котором ядро держит линк с сервером по свежему
        рукопожатию; пусто — линк не свежий или не узнать."""
        peer = self._host.link_peer()
        return "" if peer is None else rule.fresh_host(peer.endpoint, peer.handshake, self._wall())


def _fresh(peer: LinkPeer, wall: float) -> bool:
    return peer.handshake is not None and 0 <= wall - int(peer.handshake) <= rule.FRESH_S


_WHY: Final = {
    "form": "адрес не годится",
    "busy": "идёт проба другого адреса",
    "unknown": "состояние линка к серверу AWG не прочитано",
    "seen": "линк к серверу AWG на связи",
    "same": "линк уже на этом адресе",
    "recent": "этот адрес уже пробовали недавно",
    "many": "за час уже пробовали три адреса",
    "port": "ядро не знает адреса пира линка — порт взять неоткуда",
    "set": "адрес не встал в ядро линка",
}
