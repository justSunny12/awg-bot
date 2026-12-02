"""_keylink.py — линк слота глазами смены ключей и сопряжения: каким его назвать службе хоста, что прочесть в его
шлюзовой стороне. Без состояния — основа модуля: обе части ведут ключи одного линка (сопряжение ставит ключи токена
и возвращает линк, смена ключей меняет их каналом) и читают его одинаково.

`SlotLink` собирается из строки слота (или линка заявки без строки) при каждом шаге: адрес сервера в `Endpoint`
шлюзовой стороны и период поддержания связи — живые значения на момент вызова (`configs.own_host`,
`configs.keepalive`); подсети соседей по связи подсетей — только смене ключей (новая шлюзовая сторона несёт их в
`AllowedIPs`; линк заявки сопряжения их не знает, как и в 4.2.0).

Шлюзовая сторона (`link.slot_side`) — секрет: из неё выводится ключ канала и в ней закрытый ключ шлюза; значения не
пишутся ни в журнал, ни в события, ни в отказы.
"""
from __future__ import annotations

import logging
from typing import Any

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx, main_subnet
from awgbot.agent.slots._host import ran_refused
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire import envelope, keys
from awgbot.core.iface.model import ConfStage
from awgbot.core.link.model import NEIGHBOURS, Conf, SlotLink
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.types import IfName, Net4, Port

log = logging.getLogger("awgbot.agent.slots")


def slot_link(ctx: Ctx, slot: int, iface: str, port: int, cidr: str, *, peers: bool = False) -> SlotLink:
    """Линк слота для шага службы хоста; `peers` — с подсетями соседей по связи подсетей (не узнать — без них,
    строкой журнала: смена ключей важнее)."""
    host = str(ctx.configs.own_host() or "").strip() or None
    keepalive = str(ctx.configs.keepalive() or "").strip() or None
    subnet = main_subnet(ctx)
    nets: tuple[Net4, ...] = ()
    if peers:
        try:
            got = ctx.parts.lan.peer_lan_nets(SlotId(int(slot)))     # префиксы соседей, как в документе шлюзу
            nets = tuple(dict.fromkeys(Net4(str(n)) for n in got))[:NEIGHBOURS]
        except Exception as e:                            # noqa: BLE001 — соседей не узнать: линк без них
            log.warning("slots: подсети соседей слота %s для смены ключей не прочитаны: %s", slot, e)
    return SlotLink(iface=IfName(iface), port=Port(int(port)), net=Net4(cidr), endpoint_host=host, keepalive=keepalive,
                    peer_lan_nets=nets, client_subnet=None if subnet is None else Net4(subnet))


def ran_ok(op: str, ran: Ran[Any]) -> None:
    """Исход исполнителя не `ok` — отказ общей формы (`HostRefused`)."""
    if ran.end != "ok":
        raise ran_refused(op, ran)


def side(ctx: Ctx, iface: str, stage: ConfStage = "live") -> Conf:
    """Шлюзовая сторона линка (секрет). Не прочитана — `HostRefused` как есть."""
    return ctx.host.slot_side(iface, stage)


def value(conf: Conf, section: str, key: str) -> str:
    """Значение первой строки `section.key` (без учёта регистра ключа) первой такой секции; нет — пусто."""
    for line in conf.lines:
        if line.section == section and line.index == 0 and line.key.lower() == key.lower():
            return str(line.value).strip()
    return ""


def channel_key(ctx: Ctx, iface: str) -> bytes:
    """Ключ канала из закрытого ключа нынешней шлюзовой стороны линка. Не прочитана — `HostRefused`; ключа в ней
    нет или он не по форме — тоже отказом чтения (`failed{why: read}`): ключ, которого не вывести, не «нет ключа»."""
    try:
        return envelope.channel_key(keys.read_privkey(side(ctx, iface)))
    except ValueError:
        raise HostRefused(HostRefusal(op="link.slot_side", code="failed", why="read")) from None


def refusal_of(e: BaseException) -> tuple[str, str, str, str] | None:
    """(операция, код, код причины, текст системы) отказа шага службы хоста; не её отказ — `None`."""
    if isinstance(e, HostRefused):
        r = e.refusal
        return r.op, r.code, r.why or r.code, r.detail
    return None


def api_why(e: ApiError) -> str:
    """Код отказа соседа строкой журнала (без данных: в них могут быть секреты)."""
    return f"{e.name}{'/' + str(e.data.get('why')) if e.data.get('why') else ''}"


__all__ = ["api_why", "channel_key", "ran_ok", "refusal_of", "side", "slot_link", "value"]
