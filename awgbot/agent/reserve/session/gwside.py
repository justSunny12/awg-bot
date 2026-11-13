"""
gwside.py — часть пакета reserve (см. __init__): постоянные линки моих
шлюзов к резерву — сторона основы. Ключи шлюзовых сторон (`rsv_gw_links`:
по слоту — закрытый ключ шлюза, PSK, параметры стороны зоны от резерва),
обмен `slots`/`slots_ok` с резервом, раздел `reserve` документа
конфигурации шлюза (линк, состояние пересылки с номером переезда, адреса;
точка ключа кворума — раздел `quorum`, quorum/probes), взгляды шлюзов на
резерв из снимков (поле `rsv`),
Т-РУ18 «шлюз не на связи с резервом».
"""
from __future__ import annotations

import ipaddress

from awgbot.common import config, settings

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.reserve.session import endpoint
from awgbot.agent.reserve.pair.state import _LOCK
from awgbot.proto import events as ev
import logging
from typing import Any, Callable

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
wgkeys: Any = None                                  # awgbot.util.wgkeys
TG_OUT4: Any = None                                 # awgbot.infra.nftguard.common.TG_OUT4
nftguard: Any = None                                # awgbot.infra.nftguard — в момент вызова
own_host: Any = None                                # awgbot.domain.services.selfhost.own_host — в момент вызова
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveGwSideMixin: Any = None                      # прежний класс-примесь: собирает прежний путь

GW_LINK_IF = "awgrsv"
RSV_NOTIFY_MINUTES = 10


def reserve_gw_links(self) -> dict:
    return self.rsv_get("rsv_gw_links")

def _reserve_gw_slots(self) -> list:
    """Слоты с агентом новой линии — им нужен линк к резерву."""
    out = []
    for gw in self.db.gateways():
        caps = self.gwlink_agent_caps(gw.id) if hasattr(self, "gwlink_agent_caps") else []
        if "rsv1" in (caps or []):
            out.append(gw)
    return out

def reserve_slots_body(self) -> dict | None:
    """`slots` резерву: ключи шлюзовых сторон для слотов, у которых ещё нет
    стороны зоны или сменился состав; None — слать нечего."""
    if not self.reserve_paired():
        return None
    links = self.reserve_gw_links()
    want: list[dict] = []
    changed = False
    with _LOCK:
        for gw in self._reserve_gw_slots():
            key = str(gw.id)
            rec = links.get(key) or {}
            if not rec.get("priv"):
                priv, pub = wgkeys.keypair()
                rec = {"priv": priv, "pub": pub, "psk": wgkeys.psk(), "created_at": timeutil.now_iso()}
                links[key] = rec
                changed = True
            want.append({"slot": int(gw.id), "pub": rec["pub"], "psk": rec["psk"]})
        # слоты, которых больше нет, — прочь
        for key in list(links):
            if key.isdigit() and int(key) not in {g.id for g in self._reserve_gw_slots()}:
                links.pop(key)
                changed = True
        if changed:
            self.rsv_put("rsv_gw_links", links)
    view = self.rsv_get("rsv_view")
    sent = view.get("slots_sent") or []
    have_zone = all(bool((links.get(str(s["slot"])) or {}).get("zone")) for s in want)
    if sorted(s["slot"] for s in want) == sorted(sent):
        if have_zone:
            return None
        try:                                              # ответа нет — повтор не чаще раза в 5 минут
            if timeutil.elapsed(timeutil.parse_iso(str(view.get("slots_at") or ""))) < 300:
                return None
        except ValueError:
            pass
    if not want:
        return None
    return {"slots": want}

def reserve_slots_sent(self, body: dict) -> None:
    self.rsv_update("rsv_view", slots_sent=[int(s["slot"]) for s in body.get("slots") or []], slots_at=timeutil.now_iso())

def reserve_slots_ok_in(self, slots: list) -> None:
    """`slots_ok` резерва: параметры сторон зоны по слотам → документы шлюзов."""
    with _LOCK:
        links = self.reserve_gw_links()
        for item in slots or []:
            if not isinstance(item, dict):
                continue
            key = str(int(item.get("slot") or 0))
            rec = links.get(key)
            if not rec:
                continue
            rec["zone"] = {"pub": str(item.get("pub") or ""), "port": int(item.get("port") or 0),
                           "host": str(item.get("host") or ""), "cidr": str(item.get("cidr") or ""),
                           "chan": int(item.get("chan") or 0),
                           "obf": {k: str(v) for k, v in (item.get("obf") or {}).items() if k in wgkeys.OBF_KEYS}}
        self.rsv_put("rsv_gw_links", links)
    log.info("резерв: стороны зоны для %d слотов получены", len(slots or []))

# ── раздел документа ────────────────────────────────────────────────────
def gwcfg_reserve(self, gw) -> dict | None:
    """Раздел `reserve` документа слота; None — пары нет, стороны зоны нет
    или агент без rsv1 (раздел не едет — шлюз снимает линк, если был)."""
    if not self.reserve_paired():
        return None
    rec = self.reserve_gw_links().get(str(gw.id)) or {}
    zone = rec.get("zone") or {}
    if not rec.get("priv") or not zone.get("pub") or not zone.get("port") or not zone.get("cidr"):
        return None
    try:
        hosts = list(ipaddress.ip_network(zone["cidr"], strict=False).hosts())
        zone_addr, gw_addr = str(hosts[0]), str(hosts[1])
    except (ValueError, IndexError):
        return None
    ka = str(settings.get("app.client_config.keepalive_seconds", config.KEEPALIVE_SECONDS) or "25-35")
    lines = ["[Interface]", f"Address = {gw_addr}/30", f"PrivateKey = {rec['priv']}", "Table = off"]
    for k in wgkeys.OBF_KEYS:
        if zone.get("obf", {}).get(k):
            lines.append(f"{k} = {zone['obf'][k]}")
    allowed = [f"{zone_addr}/32"] + [n for n in nftguard.tunnel_nets() if n]     # РФ-трафик пользователей основы
    # выход агента в Telegram через зону второго сервера при мёртвом аплинке — только если умеют оба
    caps = self.gwlink_agent_caps(gw.id) if hasattr(self, "gwlink_agent_caps") else []
    tg = "rsvtg1" in (caps or []) and "rsvtg1" in (self.reserve_peer_state().get("caps") or [])
    if tg:
        allowed += list(TG_OUT4)
    # адрес зоны — тот, что назвал второй сервер; он сменил адрес, а шлюз до зоны не достаёт — адрес,
    # на котором его видит линк пары (`zone.alt`), порт зоны прежний
    host = str((zone.get("alt") or {}).get("ip") or zone["host"])
    lines += ["", "[Peer]", f"PublicKey = {zone['pub']}", f"PresharedKey = {rec['psk']}",
              f"AllowedIPs = {', '.join(allowed)}", f"Endpoint = {host}:{int(zone['port'])}",
              f"PersistentKeepalive = {ka}"]
    return {"self": own_host(), "name": str(config.SERVER_NAME or ""), "peer_name": self.reserve_peer_name(), "slot": int(gw.id),
            "state": self.reserve_gw_state(), "move": self.reserve_move_gen(),
            "record": self.reserve_dns_name(), "peer_host": self.reserve_peer_ip(), "chan": int(zone.get("chan") or 0),
            "tg": tg, "link": {"conf": "\n".join(lines) + "\n"}}

def reserve_gw_state(self) -> str:
    """Слово основы шлюзам: `away` — пользователи у резерва (после подъёма клона),
    `idle` — здесь (и при возврате: номер переезда закрывает пересылку)."""
    out = self.rsv_get("rsv_out")
    state, step = str(out.get("state") or "home"), str(out.get("step") or "")
    if state == "away" or (state == "leaving" and step in ("record", "release", "released")):
        return "away"
    if state == "returning" and step != "relay":
        return "away"                                     # пользователи ещё на клоне: пересылка шлюзов нужна до `back`
    return "idle"

# ── взгляды шлюзов из снимков ───────────────────────────────────────────
def reserve_gateway_views(self) -> list[dict]:
    """По слотам: имя, на связи ли с сервером, связь с резервом (из снимка),
    взгляд на основу, пересылка, адрес сервера глазами шлюза."""
    out = []
    for gw in self.db.gateways():
        snap = self.gwlink_snapshot(gw.id) if hasattr(self, "gwlink_snapshot") else {}
        rsv = (snap or {}).get("rsv") or {}
        caps = self.gwlink_agent_caps(gw.id) if hasattr(self, "gwlink_agent_caps") else []
        out.append({"slot": gw.id, "name": self._gw_name(gw) if hasattr(self, "_gw_name") else f"Шлюз {gw.id}",
                    "rsv1": "rsv1" in (caps or []), "online": bool(self.gwlink_session(gw.id)) if hasattr(self, "gwlink_session") else False,
                    "seen": str(rsv.get("seen") or ""), "since": str(rsv.get("since") or ""),
                    "primary": str(rsv.get("primary") or ""), "gen": int(rsv.get("gen") or 0),
                    "open": bool(rsv.get("open")), "state": str(rsv.get("state") or ""),
                    # адрес, по которому шлюз дошёл до этого сервера (свежее рукопожатие его линка)
                    "srv_ep": str((snap or {}).get("srv_ep") or "")})
    return out

def zone_alt(links: dict, seen_at: str, down: set[str], at: str) -> list[str] | None:
    """Подстановка адреса зоны шлюзам (`zone.alt {ip, at}` записи слота) — правкой `links` на месте.
    Второй сервер назвал адрес зоны в `slots_ok` один раз и заново не называет, пока не сменится
    состав слотов; сменил он адрес — линки моих шлюзов к его зоне мертвы. `seen_at` — адрес, на
    котором его держит линк пары (строка `Endpoint` конфига: ядро взяло его из пакетов, прошедших
    ключи пары); пусто — не записан.

    Ставится слоту из `down` (его шлюз докладывает линк к резерву лежащим), когда адрес есть и
    отличается от названного. Снимается, когда адреса сравнялись. По «линк ожил» не снимается:
    ожил он как раз на подставленном адресе — снятие вернуло бы мёртвый. Новая сторона зоны от
    второго сервера приходит записью целиком, без подстановки. Ответ: слоты, которым адрес
    поставлен сейчас; `None` — запись не менялась."""
    put: list[str] = []
    changed = False
    for key, rec in links.items():
        zone = rec.get("zone") if isinstance(rec, dict) else None
        if not isinstance(zone, dict) or not zone.get("host"):
            continue
        alt = str((zone.get("alt") or {}).get("ip") or "")
        if not seen_at or seen_at == str(zone["host"]):
            if alt and seen_at:
                zone.pop("alt")
                changed = True
        elif key in down and alt != seen_at:
            zone["alt"] = {"ip": seen_at, "at": at}
            put.append(key)
            changed = True
    return put if changed else None


def zone_alt_set(links: dict) -> bool:
    """Стоит ли подстановка адреса зоны хотя бы у одного слота."""
    return any(isinstance(rec, dict) and (rec.get("zone") or {}).get("alt") for rec in links.values())


def reserve_gw_links_tick(self) -> list[Notification]:
    """Т-РУ18: шлюз не на связи с резервом ≥ 10 мин — один раз на расхождение;
    вернулся — «снова на связи»; ни одного — отдельная строка. Тем же тактом — адрес зоны
    шлюзам, чей линк к резерву лежит (`zone_alt`)."""
    if not self.reserve_paired():
        return []
    name = self.reserve_peer_name()
    marks = dict(self.rsv_get("rsv_view").get("gw_down") or {})
    said: list[Callable[[], object]] = []                 # события — после записи отметок, как прежде отправка
    every = self.reserve_gateway_views()
    for key in set(marks) - {str(v["slot"]) for v in every}:
        marks.pop(key)                                    # слота больше нет — его отметка уходит с ним, молча
    views = [v for v in every if v["rsv1"]]
    now = timeutil.now()
    down_now = {str(v["slot"]) for v in views if v["seen"] == "down" or (v["seen"] == "absent" and v["online"])}
    # конфиг линка пары читает служба хоста: только когда есть что решать — линк шлюза к резерву
    # лежит или подстановка уже стоит (её пора сверить)
    if not config.GUEST and (down_now or zone_alt_set(self.reserve_gw_links())):
        try:
            seen_at = endpoint.conf_peer_host(self._pair_conf_text())
        except Exception as e:                            # noqa: BLE001 — не прочитан ≠ нет: подстановки не трогаю
            log.info("резерв: линк пары: конфиг не прочитан (%s) — адрес зоны шлюзам не сверяю", e)
            seen_at = None
        if seen_at is not None:
            with _LOCK:
                links = self.reserve_gw_links()
                moved = zone_alt(links, seen_at, down_now, timeutil.now_iso())
                if moved is not None:
                    self.rsv_put("rsv_gw_links", links)
            for key in moved or ():
                log.info("резерв: шлюзы для «%s»: зона слота %s — на %s (адрес линка пары)", name, key, seen_at)
    for v in views:
        key = str(v["slot"])
        down = v["seen"] == "down" or (v["seen"] == "absent" and v["online"])
        since = v.get("since") or ""
        long_enough = False
        if down and since:
            try:
                long_enough = timeutil.elapsed(timeutil.parse_iso(since), now) >= RSV_NOTIFY_MINUTES * 60
            except ValueError:
                long_enough = False
        if down and long_enough and not marks.get(key):
            marks[key] = since or timeutil.now_iso()
            told_down = {"gateway": {"id": int(v["slot"]), "name": str(v["name"])}, "peer": name, "since": since}
            said.append(lambda f=told_down: self.agent.events.emit(ev.evt_reservePair_gateway_link_down, "", f))
        elif not down and marks.get(key):
            marks.pop(key, None)
            told_up = {"gateway": {"id": int(v["slot"]), "name": str(v["name"])}, "peer": name}
            said.append(lambda f=told_up: self.agent.events.emit(ev.evt_reservePair_gateway_link_up, "", f))
    if views and all(str(v["slot"]) in marks for v in views) and not self.rsv_get("rsv_view").get("gw_all_down"):
        self.rsv_update("rsv_view", gw_all_down=True)
        told_all = {"peer": name, "since": min(marks.values())}
        said.append(lambda f=told_all: self.agent.events.emit(ev.evt_reservePair_gateways_all_down, "", f))
    elif self.rsv_get("rsv_view").get("gw_all_down") and not all(str(v["slot"]) in marks for v in views):
        self.rsv_update("rsv_view", gw_all_down=False)
    self.rsv_update("rsv_view", gw_down=marks)
    for say in said:
        say()
    return []
