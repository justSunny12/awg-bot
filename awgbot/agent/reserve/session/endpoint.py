"""endpoint.py — адрес второй стороны линка пары и «где меня видят».

«Каждый помнит, где видел второго». Ядро меняет адрес пира только по пакетам, прошедшим ключи линка и PSK, поэтому
адрес, с которого ядро видит вторую сторону, — факт, а не слово второй стороны. Такт `reserve.endpoint` читает пира
линка пары и, если рукопожатие свежее (`SEEN_FRESH_S`), а адрес отличается от строки `Endpoint` конфига, пишет его в
конфиг без переподъёма (`PairHost.endpoint_put`). Мимолётный адрес не пишется: тот же адрес должен быть виден два
такта подряд и приём между ними расти; прошлое наблюдение (`SeenEp`) — в строке автомата, а не в памяти процесса:
перезапуск между тактами счёт не обнуляет, если запись моложе `SEEN_TWICE_S`. Имя в строке `Endpoint` (его вписал
администратор) не трогается. При идущем приглашении и до подтверждения пары адрес не запоминается. Сменился адрес, а
не только порт, — событие `evt_reservePair_peer_address_changed` раз на адрес.

Тот же адрес без порта — поле `st.you` (до подтверждения пары — пусто). Приёмник сверяет `you` второй стороны с
собственным адресом сервера сейчас (`OwnAddr.own_ip`: адрес или последнее разрешение имени; не определился — сверки
нет, это не «отличается»): расхождение появилось («совпадало → нет») — `evt_reservePair_own_address_differs.pair`
один раз на адрес; «не совпадало с самого начала» (сервер с двумя адресами) — ни одного события; совпало снова —
отметка «сказано» снимается, и новое расхождение (хоть с тем же адресом) говорится снова. То же расхождение называет
шлюз, дошедший до сервера не по собственному адресу (`gw_seen` из снимка; сверка — этим тактом): вариант `gateway`,
отметка «сказано» общая — об одном адресе говорится один раз. Отметки и события — одной транзакцией сеанса.
"""
from __future__ import annotations

import re
import threading
from dataclasses import replace
from datetime import datetime

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.acts.model import PeerAddr
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import PairView
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.reserve.session import table
from awgbot.agent.reserve.session._ctx import OWNER, Ctx, log
from awgbot.agent.reserve.session.model import SEEN_TWICE_S, EndpointRefused, Marks, SeenEp, SelfSeen, SessionData
from awgbot.agent.wire.pair.st import St
from awgbot.common import srvaddr
from awgbot.core.link.model import Endpoint, PairLink
from awgbot.proto.types import Addr4, Bytes, Moment

_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z")   # метка имени: дефис не по краям


class Endpoints:
    def __init__(self, c: Ctx) -> None:
        self._c = c
        self._lock = threading.Lock()
        self._you: Addr4 | None = None
        self._gw: dict[int, tuple[Addr4, Addr4]] = {}

    # ── чтения ───────────────────────────────────────────────────────────────
    def you(self) -> Addr4 | None:
        with self._lock:
            return self._you

    def read(self) -> PeerAddr:
        """`peer_addr`: адрес в конфиге линка, в ядре, возраст рукопожатия, поднят ли линк."""
        c = self._c
        peer = c.store.peer()
        if peer is None:
            return PeerAddr(conf="", kernel="", handshake_age=None, up=False)
        st = c.pair_host.state(peer.link)
        got = c.peers.link_live(peer.link)
        age: int | None = None
        if got.handshake is not None:
            try:
                age = max(0, int((c.clock.now() - c.clock.parse(got.handshake)).total_seconds()))
            except ValueError:
                age = None
        return PeerAddr(conf=str(st.endpoint or "")[:64], kernel=str(got.endpoint or "")[:64], handshake_age=age,
                        up=st.up)

    # ── адрес руками ─────────────────────────────────────────────────────────
    def put(self, endpoint: str) -> PeerAddr:
        """`peer_addr_put`: «адрес[:порт]» в конфиг линка без переподъёма; порт не назван — прежний."""
        c = self._c
        host, port = _parse(endpoint)
        if not host:
            raise EndpointRefused("invalid")
        peer = c.store.peer()
        if peer is None:
            raise EndpointRefused("no_pair")
        try:
            st = c.pair_host.state(peer.link)
        except HostRefused as e:
            raise EndpointRefused("host", e.refusal.code) from None
        if st.rekey:
            raise EndpointRefused("rekey")
        had_host, had_port = srvaddr.split(st.endpoint or "")
        port = port or had_port or int(peer.peer_port)
        ep = f"{host}:{port}"
        try:
            c.pair_host.endpoint_put(PairLink(iface=peer.link, net=peer.cidr, port=peer.pair_port), Endpoint(ep))
        except (HostRefused, LinkRefused) as e:
            log.info("канал пары: адрес второй стороны %s не записан: %s", ep, e)
            raise EndpointRefused("host") from None
        moved = srvaddr.unicast(host) if srvaddr.unicast(host) != srvaddr.unicast(had_host) else ""
        self._mark(peer.name, seen_ep=None, tell=Addr4(moved) if moved else None)
        return self.read()

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> tuple[str, int | None, float] | None:
        """«Запомнить адрес», `you`, отложенная сверка по словам шлюзов. Ответ — наблюдение пира линка пары (адрес,
        рукопожатие, «сейчас») подсказке шлюзам основы; пары нет, идёт приглашение или не прочитано — `None`."""
        c = self._c
        peer = c.store.peer()
        if peer is None:
            self.forget()
            return None
        try:
            pv = c.engine.view(PairView)
            confirmed, inviting = pv.confirmed, pv.state in ("waiting", "connected", "accepted")
        except Exception:                                 # noqa: BLE001 — автомата пары нет: подтверждена
            confirmed, inviting = True, False
        if inviting:
            self.forget()
            return None
        self._gateways(peer.name)
        try:
            got = c.peers.link_live(peer.link)
        except Exception as e:                            # noqa: BLE001 — не прочитан ≠ адреса нет
            log.info("канал пары: линк пары не прочитан (%s) — адрес второй стороны не сверяю", e)
            return None
        ep = str(got.endpoint or "")
        now = c.clock.now()
        hs = None
        if got.handshake is not None:
            try:
                hs = int(c.clock.parse(got.handshake).timestamp())
            except ValueError:
                hs = None
        seen = (ep, hs, now.timestamp())
        host = srvaddr.fresh_host(ep, hs, now.timestamp()) if confirmed else ""
        with self._lock:
            self._you = Addr4(host) if host else None     # до подтверждения пары — ни `you`, ни записи
        if not host:
            return seen
        try:
            st = c.pair_host.state(peer.link)
        except Exception as e:                            # noqa: BLE001 — не прочитан ≠ адреса нет
            log.info("канал пары: конфиг линка пары не прочитан (%s) — адрес второй стороны не сверяю", e)
            return seen
        had = str(st.endpoint or "")
        data = c.own_data()
        if had == ep:
            if data.seen_ep is not None:
                self._mark(peer.name, seen_ep=None, tell=None)
            return seen
        had_host = srvaddr.split(had)[0]
        if had and not srvaddr.unicast(had_host):
            return seen                                   # имя вписал администратор — его и держим
        prev, moment = data.seen_ep, c.clock.moment(now)
        fresh = prev is not None and prev.ep == ep and int(got.rx) > int(prev.rx) and _twice(c, prev.at, now)
        if not fresh:
            self._mark(peer.name, seen_ep=SeenEp(ep=ep[:64], at=moment, rx=Bytes(int(got.rx))), tell=None)
            return seen
        try:
            c.pair_host.endpoint_put(PairLink(iface=peer.link, net=peer.cidr, port=peer.pair_port), Endpoint(ep))
        except (HostRefused, LinkRefused) as e:
            log.info("канал пары: адрес второй стороны %s не записан: %s", ep, e)  # следующий такт — с этой записи
            self._mark(peer.name, seen_ep=SeenEp(ep=ep[:64], at=moment, rx=Bytes(int(got.rx))), tell=None)
            return seen
        log.info("канал пары: адрес второй стороны записан — %s (был %s)", ep, had or "не записан")
        moved = bool(had) and srvaddr.unicast(had_host) != host   # первая запись и смена порта — без слова
        self._mark(peer.name, seen_ep=None, tell=Addr4(host) if moved else None)
        return seen

    def forget(self) -> None:
        with self._lock:
            self._you = None
            self._gw.clear()

    def _mark(self, peer: str, *, seen_ep: SeenEp | None, tell: Addr4 | None) -> None:
        """Отметки адреса второй стороны — переходом `tick:marks`; новый адрес (`tell`), о котором ещё не сказано, —
        событие той же транзакцией (раз на адрес)."""
        c = self._c
        with c.kernel.tx(immediate=True, owner=OWNER) as cur:
            data = c.own_data()
            say = tell is not None and tell != data.ep_told
            marks = Marks(seen_ep=seen_ep, ep_told=tell if tell is not None else data.ep_told,
                                self_seen=data.self_seen)
            if marks == Marks(seen_ep=data.seen_ep, ep_told=data.ep_told, self_seen=data.self_seen):
                return                                    # нечего писать: такт без изменений не стоит фиксации
            c.engine.send(table.KEY, Event(table.EV_MARKS, marks), cur=cur)
            if say:
                c.events.emit("evt_reservePair_peer_address_changed", "", {"peer": peer, "addr": tell})

    # ── «где меня видят» ─────────────────────────────────────────────────────
    def gw_seen(self, slot: int, srv_ep: Addr4 | None) -> None:
        """Снимок своего шлюза: адрес, по которому он дошёл до сервера, — парой с собственным адресом на этот
        момент; сверка — тактом."""
        if srv_ep is None or not srvaddr.unicast(srv_ep):
            return
        try:
            if not self._c.store.paired():
                return
            own = self._c.own.own_ip()
        except Exception as e:                            # noqa: BLE001 — не узнать: сверки нет
            log.info("канал пары: собственный адрес не прочитан: %s", e)
            return
        if own is None:
            return
        with self._lock:
            self._gw[int(slot)] = (Addr4(srvaddr.unicast(srv_ep)), own)

    def _gateways(self, peer: str) -> None:
        with self._lock:
            pending, self._gw = self._gw, {}
        for slot, (seen, own) in sorted(pending.items()):
            try:
                self._self_seen(peer, seen, own, slot=slot)
            except Exception as e:                        # noqa: BLE001 — не записалось: следующий снимок повторит
                log.warning("канал пары: сверка адреса по слову шлюза %s не прошла: %s", slot, e)

    def st_seen(self, st: St) -> None:
        """`st.you` второй стороны против собственного адреса сейчас."""
        you = srvaddr.unicast(st.you)
        if not you:
            return
        own = self._c.own.own_ip()
        if own is None:
            return
        self._self_seen(self._c.store.peer_name(), Addr4(you), own, slot=None)

    def _self_seen(self, peer: str, seen: Addr4, own: Addr4, *, slot: int | None) -> None:
        c = self._c
        with c.kernel.tx(immediate=True, owner=OWNER) as cur:
            data: SessionData = c.own_data()
            prev = data.self_seen
            fields: dict[str, object]
            if slot is not None:
                if seen == own or (prev is not None and (prev.told == seen or (prev.gw_ip == seen
                                                                               and prev.gw_own == own))):
                    return
                mark = replace(prev or SelfSeen(you=None, ok=False, told=None), gw_ip=seen, gw_own=own)
                name = _slot_name(c, slot)
                tell, variant = True, "gateway"
                fields = {"gateway": {"id": slot, "name": name}, "seen": seen, "own": own}
            else:
                ok = seen == own
                told = None if ok else (prev.told if prev is not None else None)
                gw_same = prev is not None and prev.gw_ip == seen and prev.gw_own == own
                tell = prev is not None and prev.ok and not ok and told != seen and not gw_same
                mark = SelfSeen(you=seen, ok=ok, told=seen if tell else told,
                                gw_ip=prev.gw_ip if prev is not None else None,
                                gw_own=prev.gw_own if prev is not None else None)
                variant = "pair"
                fields = {"peer": peer, "seen": seen, "own": own}
            if mark == prev:
                return
            c.engine.send(table.KEY, Event(table.EV_MARKS, Marks(seen_ep=data.seen_ep, ep_told=data.ep_told,
                                                                  self_seen=mark)), cur=cur)
            if tell:
                log.warning("канал пары: %s видит этот сервер с %s, а свой адрес записан как %s",
                            f"шлюз {slot}" if slot is not None else "второй сервер", seen, own)
                c.events.emit("evt_reservePair_own_address_differs", variant, fields)


def _slot_name(c: Ctx, slot: int) -> str:
    try:
        return str(c.slots.get(slot).name)
    except Exception:                                     # noqa: BLE001 — имя не прочиталось: номером
        return str(slot)


def _twice(c: Ctx, at: Moment, now: datetime) -> bool:
    """Прошлое наблюдение моложе `SEEN_TWICE_S` — «два такта подряд» про него."""
    try:
        age = (now - c.clock.parse(at)).total_seconds()
    except ValueError:
        return False
    return 0 <= age <= SEEN_TWICE_S


def _parse(endpoint: str) -> tuple[str, int]:
    """(хост, порт) из «адрес[:порт]»: адрес — IPv4 одноадресный или полное имя узла (с точкой; одно слово без точки —
    не адрес); порт не назван — 0; не по форме — ("", 0)."""
    text = str(endpoint or "").strip()
    if ":" in text:
        host, port = srvaddr.split(text)
        if not host or not port:
            return "", 0
    else:
        host, port = text, 0
    if srvaddr.unicast(host):
        return srvaddr.unicast(host), port
    return (host, port) if _name(host) else ("", 0)


def _name(host: str) -> bool:
    """Полное имя узла: не длиннее 253, метки через точку (не меньше двух), последняя — не одни цифры."""
    labels = host.split(".")
    return (len(host) <= 253 and len(labels) >= 2 and all(_LABEL.match(x) for x in labels)
            and not labels[-1].isdigit())


__all__ = ["Endpoints"]
