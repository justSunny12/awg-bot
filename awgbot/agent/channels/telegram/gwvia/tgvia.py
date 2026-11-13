"""
tgvia.py — часть пакета reserve агента (см. __init__): выход агента в Telegram
через линк к резерву `awgrsv`, когда аплинк молчит,
и немедленный перерезолв аплинка по записи у авторитетного сервера.

Обход — метка 0x53 на сокеты Bot API процесса агента (`reserve-gw-setup.sh
--tg on`): они уходят в `awgrsv`, зона второго сервера пересылает только
`tcp 443` на набор Telegram через свой veth `awggx`. Включить: раздел
`reserve` с флагом `tg` (основа кладёт его, когда у агента и у второго
сервера есть `rsvtg1`), рукопожатие аплинка старше HANDSHAKE_STALE, а
`awgrsv` — свежее. Выключить: рукопожатие аплинка свежее и проба через
аплинк ответила два раза подряд; во время обхода проба идёт раз в 60 с ±
40 % — у аплинка без keepalive иначе не было бы трафика. На каждом
переключении runtime пересоздаёт сессию Bot API (живые соединения остались
бы на прежнем пути) и после включения спрашивает `getMe`. Аплинка нет —
решать не по чему, обхода нет. Отметки — в разделе (`tg_via`, `tg_since`),
они переживают новый документ (`_KEEP_KEYS`).

Перерезолв сразу: повод — `state{serving, move}` резерва с номером больше
виденного (адрес — второй сервер) и слово возврата (раздел `reserve` с
`idle` и `move` не меньше номера резерва — адрес основы); адрес берётся из
записи у авторитетного сервера (`uplink.reresolve_now`), не из кэша
резолвера. Один раз на номер переезда; запасной путь раз в минуту по
рукопожатию — без изменений.
"""
from __future__ import annotations

import socket
import struct
import time

from awgbot.common import config
from awgbot.proto import events as ev
from awgbot.common import backoff
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
STORE_LOCK: Any = None                              # awgbot.domain.gateway.reserve.store.STORE_LOCK
_write: Any = None                                  # awgbot.domain.gateway.reserve.store._write
_thread_of: Any = None                              # awgbot.domain.gateway.reserve.store._thread_of
log: Any = None                                     # awgbot.domain.gateway.base.log
timeutil: Any = None                                # awgbot.util.timeutil
gwguard: Any = None                                 # awgbot.infra.gwguard — в момент вызова
rsvlink: Any = None                                 # awgbot.infra.gwguard.rsv — в момент вызова
uplink: Any = None                                  # awgbot.domain.gateway.reserve.uplink — в момент вызова
uplinktxn: Any = None                               # awgbot.infra.gwguard.uplinktxn — в момент вызова
netsock: Any = None                                 # awgbot.infra.netsock — в момент вызова
ReserveTgViaMixin: Any = None                       # прежний класс-примесь: собирает прежний путь


CHECK_EVERY_S = 15            # рукопожатия аплинка и awgrsv — не чаще
ASSERT_EVERY_S = 600          # пока обход включён — --tg on заново (cgroup юнита после перезапуска новый)
RERESOLVE_EVERY_S = 20        # повтор перерезолва по записи (± 40 %), пока запись не дала адрес
RERESOLVE_MAX_S = 600         # дольше не повторяем: запасной путь по рукопожатию
PROBE_EVERY_S = 60            # проба аплинка во время обхода (± 40 %)
OFF_STREAK = 2                # ответов пробы подряд при свежем рукопожатии — обход выключен


def reserve_tgvia_tick(self, now: float | None = None) -> list[tuple]:
    """Действия: ("tg", "on"|"off") — обвязка и сессия Bot API; ("reresolve",
    {name, expect, why, move}) — Endpoint аплинка по записи; ("push",)."""
    now = time.monotonic() if now is None else now
    cur = self.reserve_section()
    if not cur:
        self.__dict__.pop("_tgvia", None)
        return []
    actions: list[tuple] = []
    actions += self._reresolve_tick(cur, now)
    st = self.__dict__.setdefault("_tgvia", {"at": 0.0, "probe_at": 0.0, "streak": 0, "assert_at": None})
    via = bool(cur.get("tg_via"))
    if via and (st.get("assert_at") is None or now - float(st["assert_at"]) >= ASSERT_EVERY_S):
        st["assert_at"] = now
        actions.append(("tg_assert", "on"))              # после перезапуска агента правило метки надо ставить заново
    if not cur.get("tg") or not self._tgvia_link_present():
        if via:
            actions += self._tgvia_off(cur, "раздел без флага tg или линка нет")
        return actions
    if now - float(st["at"]) < CHECK_EVERY_S:
        return actions
    st["at"] = now
    iface = self._tgvia_uplink_if()
    if not iface:
        if via:
            actions += self._tgvia_off(cur, "аплинка нет")
        return actions
    uplink_stale = self._tgvia_stale(iface)
    if not via:
        if uplink_stale and self._tgvia_fresh(self._tgvia_rsv_if()):
            actions += self._tgvia_on(cur, now)
        return actions
    # обход включён: проба аплинка раз в 60 с ± 40 %, два ответа подряд при свежем рукопожатии — выключить;
    # проба — к резолверу подсети пользователей через аплинк, куда бы он ни смотрел (дома или на клон)
    if now >= float(st["probe_at"]):
        st["probe_at"] = now + backoff.jitter(PROBE_EVERY_S)
        ok = (not uplink_stale) and self._tgvia_probe(iface, self.__dict__.setdefault("_tgvia_resolver", {}))
        st["streak"] = st["streak"] + 1 if ok else 0
        if st["streak"] >= OFF_STREAK:
            actions += self._tgvia_off(cur, "аплинк снова отвечает")
    return actions

# ── переключения ────────────────────────────────────────────────────────
def _tgvia_on(self, cur: dict, now: float) -> list[tuple]:
    since = timeutil.now_iso()
    with STORE_LOCK:
        fresh = self.reserve_section() or cur             # свежий: проба и рукопожатия шли вне замка
        fresh.update(tg_via=True, tg_since=since)
        # в очередь событий — до записи раздела: Т-К24 не теряется, если аплинк мёртв и отправка не
        # дошла (повтор держит очередь); нить — этот эпизод обхода: его конец снимает ждущую заметку
        peer = str(fresh.get("peer_name") or "")
        self.agent.events.emit(ev.evt_gateway_tg_via_reserve, "", {
            "server": str(fresh.get("name") or ""), **({"reserve": peer} if peer else {}), "since": since})
        _write(fresh, self._RSV_STORE)
    cur.update(tg_via=True, tg_since=since)
    st = self.__dict__.setdefault("_tgvia", {})
    st.update(probe_at=now + backoff.jitter(PROBE_EVERY_S), streak=0)
    log.warning("обход: аплинк молчит с %s, Telegram — через awgrsv", since)
    return [("tg", "on"), ("push",)]

def _tgvia_off(self, cur: dict, why: str) -> list[tuple]:
    with STORE_LOCK:
        fresh = self.reserve_section() or cur             # свежий: проба шла вне замка
        since = str(fresh.get("tg_since") or "")
        if since:
            # эпизод обхода кончился — ждущая заметка о нём уже неправда: снята, пока отметка не стёрта
            self.agent.events.withdraw(_thread_of(ev.evt_gateway_tg_via_reserve, {"since": since}))
        fresh.update(tg_via=False, tg_since="")
        _write(fresh, self._RSV_STORE)
    cur.update(tg_via=False, tg_since="")
    st = self.__dict__.setdefault("_tgvia", {})
    st.update(streak=0)
    log.info("обход: %s — Telegram через аплинк", why)
    return [("tg", "off"), ("push",)]

# ── факты ───────────────────────────────────────────────────────────────
def _tgvia_uplink_if() -> str:
    try:
        return config.GW_UPLINK_IF or gwguard.uplink_interface()
    except Exception:                                     # noqa: BLE001
        return ""

def _tgvia_rsv_if() -> str:
    return str(getattr(rsvlink, "RSV_IF", "awgrsv") or "awgrsv")

def _tgvia_link_present() -> bool:
    try:
        return bool(rsvlink.present())
    except Exception:                                     # noqa: BLE001
        return False

def _tgvia_probe(iface: str, memo: dict | None = None) -> bool:
    """DNS-запрос к резолверу сервера через аплинк — любой ответ: аплинк жив (до основы дома
    или до её клона после переезда). Конфиг аплинка DNS не несёт (выдача шлюзу вырезает его,
    configgen.gateway_uplink_conf), а адрес сервера в подсети пользователей зависит от
    раскладки: у новой — .1, у прежней — .0 (сеть). Порядок: `DNS =` конфига, если он вписан
    руками; .1; .0. Ответивший адрес запоминается (`memo`) — дальше спрашивается только он:
    раскладка на ходу не меняется, а молчание сервера — не повод перебирать адреса."""
    cands = ReserveTgViaMixin._tgvia_resolvers(iface)
    known = str((memo or {}).get(iface) or "")
    if known in cands:
        return _dns_probe(known, iface)
    for resolver in cands:
        if _dns_probe(resolver, iface):
            if memo is not None:
                memo[iface] = resolver
            return True
    return False

def _tgvia_resolvers(iface: str) -> list[str]:
    import ipaddress
    import re
    out: list[str] = []
    try:
        with open(uplinktxn.uplink_conf_path(iface), encoding="utf-8") as f:
            m = re.search(r"(?m)^\s*DNS\s*=\s*([0-9.]+)", f.read())
        if m:
            out.append(m.group(1))
    except (OSError, ValueError):
        pass
    try:
        subnet = str(gwguard.unit_env("CLIENT_SUBNET") or "").strip()
        net = ipaddress.IPv4Network(subnet, strict=False) if subnet else None
    except Exception:                                     # noqa: BLE001 — нет юнита или кривая строка
        net = None
    if net is not None and net.num_addresses >= 4:
        for host in (net.network_address + 1, net.network_address):   # новая раскладка, прежняя
            if str(host) not in out:
                out.append(str(host))
    return out

# ── перерезолв сразу: повтор, пока запись не дала адрес ─────────
def _reresolve_tick(self, cur: dict, now: float) -> list[tuple]:
    pending = cur.get("reresolve_pending")
    if not isinstance(pending, dict) or not pending.get("expect"):
        return []
    st = self.__dict__.setdefault("_reresolve", {"next": 0.0, "since": None, "key": None})
    key = (str(pending.get("why") or ""), int(pending.get("move") or 0))
    if st["key"] != key:
        st.update(key=key, since=now, next=now)
    if now - float(st["since"]) > RERESOLVE_MAX_S:
        with STORE_LOCK:
            fresh = self.reserve_section()
            if fresh:
                fresh["reresolve_pending"] = None
                _write(fresh, self._RSV_STORE)
        cur["reresolve_pending"] = None
        log.info("аплинк: перерезолв по записи (%s, move %s) не удался за %d с — запасной путь по рукопожатию",
                 key[0], key[1], RERESOLVE_MAX_S)
        return []
    if now < float(st["next"]):
        return []
    st["next"] = now + backoff.jitter(RERESOLVE_EVERY_S)
    return [("reresolve", dict(pending))]

def reserve_reresolve_done(self, pending: dict, result: str) -> None:
    """Исход `uplink.reresolve_now`: адрес встал или уже тот — повод закрыт."""
    if result not in ("set", "same", "skip:ip", "skip:no-uplink", "skip:no-endpoint", "skip:other-name"):
        return
    with STORE_LOCK:
        cur = self.reserve_section()
        cur_p = cur.get("reresolve_pending")
        if isinstance(cur_p, dict) and (str(cur_p.get("why")), int(cur_p.get("move") or 0)) == \
                (str(pending.get("why")), int(pending.get("move") or 0)):
            cur["reresolve_pending"] = None
            _write(cur, self._RSV_STORE)

def _tgvia_stale(iface: str) -> bool:
    """Рукопожатие аплинка старше HANDSHAKE_STALE или его не было; `unknown` — не
    мёртв (разовый сбой команды не решает за аплинк)."""
    state, age = gwguard.handshake_state(iface)
    if state == "ok":
        return age is None or age >= uplink.HANDSHAKE_STALE
    return state == "never"

def _tgvia_fresh(iface: str) -> bool:
    state, age = gwguard.handshake_state(iface)
    return state == "ok" and age is not None and age < uplink.HANDSHAKE_STALE

def reserve_tgvia_view(self) -> dict:
    """Для панели: {via, since}; пусто — обхода нет."""
    cur = self.reserve_section()
    if not cur.get("tg_via"):
        return {}
    return {"via": True, "since": str(cur.get("tg_since") or "")}


__all__ = ["ReserveTgViaMixin"]


UPLINK_PROBE_TIMEOUT = 2.0
UNBOUND_SAY_EVERY_S = 600     # «проба без привязки» — в журнал не чаще, на интерфейс
_unbound_said: dict[str, float] = {}


def _dns_probe(resolver: str, iface: str, timeout: float = UPLINK_PROBE_TIMEOUT) -> bool:
    """Один DNS-запрос (A «.») к резолверу через интерфейс; любой ответ — жизнь.
    Сокет, привязанный к интерфейсу, открывает служба хоста. Её отказ пробу не
    отменяет: запрос уходит без привязки, как уходил при отказе привязки и прежде,
    но причина — в журнале."""
    qid = int(time.time()) & 0xFFFF
    msg = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + b"\x00" + struct.pack(">HH", 2, 1)
    try:
        s = netsock.uplink_dns(iface)
    except OSError as e:
        now = time.monotonic()
        if now - _unbound_said.get(iface, -UNBOUND_SAY_EVERY_S) >= UNBOUND_SAY_EVERY_S:
            _unbound_said[iface] = now
            log.info("обход: проба аплинка %s — без привязки к интерфейсу: %s", iface, e)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.sendto(msg, (resolver, 53))
        data, _ = s.recvfrom(512)
        return len(data) >= 12 and data[:2] == msg[:2]
    except OSError:
        return False
    finally:
        s.close()
