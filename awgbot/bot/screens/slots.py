"""slots.py — экраны слотов шлюзов (карточка, «✏️ Изменить», роутер, диалоги слота) над модулем
слотов агента.

Тексты и клавиатуры экранов слотов читают состояние слота словарём прежней сборки: строка слота
(`gateway` и `device` — объекты с прежними именами полей, `active`, `link_ok`, `display`, смена
ключей, пинг, сопряжение), к строке слота карточки — внешний адрес, связь подсетей, адреса в
туннеле, канал, бот шлюза, SMB, свои списки, копия настроек, «шлюз без бота», непрочитанное на
шлюзе и строки всех слотов (`states`). Здесь этот словарь собирается из ответа `slots.card` —
те же ключи и значения, тексты не меняются. Строка набора обновлений приходит снаружи (у модуля
слотов её нет), замер пинга при открытии — отдельным действием модуля (`slots.ping`).

Файл ходит только к агенту, но в перечень тонких не входит: SMB слота тексты карточки читают под
ключом `services` прежней сборки, а это слово сторож тонких файлов не пропускает и ключом.
"""
from __future__ import annotations

import typing
from dataclasses import dataclass, field
from typing import Any

from awgbot.agent.slots.model import Card, ChannelCard, Row, Slot, SlotId
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Max, Min


@dataclass(frozen=True)
class GatewayView:
    """Слот под прежними именами полей строки слота (`device_id`, `lan_mode` …)."""
    id: int
    device_id: int
    link_if: str
    link_port: int
    link_cidr: str
    preferred: bool
    label: str
    created_at: str
    lan_mode: bool
    lan_subnets: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DeviceView:
    """Устройство слота под прежними именами полей (расход месяца — со стороны сервера)."""
    id: int
    name: str
    traffic_rx_month: int
    traffic_tx_month: int


def gateway_of(s: Slot) -> GatewayView:
    return GatewayView(id=int(s.id), device_id=int(s.device), link_if=str(s.link_if), link_port=int(s.link_port),
                       link_cidr=str(s.link_cidr), preferred=bool(s.preferred), label=s.label,
                       created_at=str(s.created_at), lan_mode=bool(s.lan_mode), lan_subnets=[str(n) for n in s.lan_subnets])


def row_state(r: Row) -> dict[str, Any]:
    """Строка слота словарём прежней сборки (`gateway_states`)."""
    dev = r.device
    return {
        "gateway": gateway_of(r.gateway),
        "device": None if dev is None else DeviceView(id=int(dev.id), name=dev.name, traffic_rx_month=dev.rx_month,
                                                      traffic_tx_month=dev.tx_month),
        "active": r.active, "preferred": bool(r.gateway.preferred), "link_ok": r.gateway.link_ok,
        "handshake_age": r.gateway.handshake_age, "unavailable": r.unavailable, "down_ticks": r.down_ticks,
        "up_ticks": r.up_ticks, "down_since": r.down_since, "display": r.display,
        "rekey": {"state": r.rekey.state, "auto": r.rekey.auto, "fp": r.rekey.fp},
        "ping": None if r.ping is None else (r.ping.ms, r.ping.at),
        "join": {} if r.join_card is None else {"state": r.join_card.state, "until": r.join_card.until},
    }


def _esc(s: object) -> str:
    """Экранирование имени в ссылке — как у прежней сборки ссылок на карточки (кавычки как есть)."""
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def card_link(bot: str, slot: int, name: str) -> str:
    """Имя слота ссылкой на его карточку (`/start gw-<слот>`); без имени бота — текстом."""
    return f'<a href="https://t.me/{bot}?start=gw-{int(slot)}">{_esc(name)}</a>' if bot else _esc(name)


def _channel(ch: ChannelCard | None) -> dict[str, Any] | None:
    if ch is None:
        return None
    cfg = ch.cfg
    return {
        "online": ch.online, "ever": ch.ever, "link_fresh": ch.link_fresh, "seen": ch.seen, "age": ch.age,
        "agent": ch.agent, "awg_gen": ch.awg_gen, "awg_gen_mine": ch.awg_gen_mine, "has_snap": ch.has_snap,
        "egress_gw": ch.egress_gw, "outdated": ch.outdated, "clock_skew": ch.clock_skew,
        "lists": {} if ch.lists is None else {"ok": ch.lists.ok, "error": ch.lists.error},
        "error": ch.error,
        "peer_nets": None if ch.peer_nets is None else {"ok": ch.peer_nets.ok, "missing": list(ch.peer_nets.missing)},
        "lan_addr": ch.lan_addr,
        "cfg": {"gen": cfg.gen, "due": list(cfg.due), "failed": {f.section: f.why for f in cfg.failed},
                "wait": list(cfg.wait), "declined": list(cfg.declined), "applied_at": cfg.applied_at,
                "env_err": cfg.env_err, "link_err": cfg.link_err, "uplink_err": cfg.uplink_err,
                "uplink_fp": cfg.uplink_fp},
    }


def card_state(card: Card, *, bot: str, fleet: dict[str, Any] | None = None,
               ping_ms: int | None = None) -> dict[str, Any]:
    """Состояние карточки слота словарём прежней сборки (`screen_state`): `bot` — имя бота для
    ссылок, `fleet` — строка набора обновлений (`None` — её нет), `ping_ms` — замер при открытии,
    когда пинга в памяти нет."""
    states = [row_state(r) for r in card.rows]
    st = next(x for x in states if x["gateway"].id == int(card.slot))
    active = next((x for x in states if x.get("active")), None)
    st["active_display"] = active["display"] if active else ""
    st["states"] = states
    cached = st.get("ping")
    st["ping_ms"] = cached[0] if cached is not None else ping_ms
    st["ext_ip"] = card.ext_ip
    st["peer_nets"] = list(card.peer_nets)
    st["peer_links"] = [card_link(bot, n.slot, n.name) for n in card.peer_links]
    sp = card.lan_space
    st["lan_space"] = {"problem": sp.problem, "key": sp.key, "error": sp.error,
                       "issues": [{"kind": it.kind, "net": it.net, "twin": it.twin, "other": it.other,
                                   "other_twin": it.other_twin, "blocks_link": it.blocks_link} for it in sp.issues]}
    st["lan_twins"] = [(t.real, t.twin) for t in card.lan_twins]
    st["bot_username"] = bot
    st["channel"] = _channel(card.channel)
    me = card.agent_bot
    st["agent_bot"] = {} if me is None else {"username": me.username, "name": me.name}
    smb = card.smb
    st["services"] = {} if smb is None else {"own": smb.own, "peer": smb.peer, "state": smb.state,
                                              "error": smb.error, "tunnel": smb.tunnel}
    own = card.own_lists
    st["own_lists"] = {} if own is None else {"vpn": own.vpn, "ru": own.ru, "state": own.state, "error": own.error}
    st["i1"] = card.i1 or None
    if fleet is not None:
        st["fleet"] = fleet
    if card.keep is not None:
        st["keep"] = {"state": card.keep.state, "at": card.keep.at, "asked": card.keep.asked}
    st["no_bot"] = card.no_bot
    if card.attn is not None:
        st["attn"] = card.attn
    return st


def lazy_ping(card: Card) -> bool:
    """Замерить пинг при открытии карточки: в памяти замера нет и недавний не отказал."""
    row = next((r for r in card.rows if int(r.gateway.id) == int(card.slot)), None)
    return row is not None and row.ping is None and not card.ping_failed


def gone(e: ApiError) -> bool:
    """Слота нет (сняли между нажатием и чтением)."""
    return e.name == "failed" and e.data.get("why") == "no_slot"


def numbered(slot: int) -> bool:
    """Номер в пределах договора; вне их (`gw-0` в ссылке, кнопка без номера) слота нет."""
    low = next(m.n for m in typing.get_args(SlotId)[1:] if isinstance(m, Min))
    high = next(m.n for m in typing.get_args(SlotId)[1:] if isinstance(m, Max))
    return low <= int(slot) <= high


async def slot_of(agent: Any, slot: int) -> Slot | None:
    """Слот одним чтением; слота нет — `None`."""
    if not numbered(slot):
        return None
    try:
        got: Slot = await agent.slots.get(int(slot))
    except ApiError as e:
        if gone(e):
            return None
        raise
    return got


async def card(agent: Any, slot: int) -> Card | None:
    """Карточка слота одним чтением (в пачку она не идёт); слота нет — `None`."""
    if not numbered(slot):
        return None
    try:
        got: Card = await agent.slots.card(int(slot))
    except ApiError as e:
        if gone(e):
            return None
        raise
    return got


__all__ = ["DeviceView", "GatewayView", "card", "card_link", "card_state", "gateway_of", "gone", "lazy_ping",
           "numbered", "row_state", "slot_of"]
