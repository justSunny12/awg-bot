"""_keylink.py — линк слота, каким его назвать службе хоста, и что прочесть в его шлюзовой стороне. Без состояния —
основа модуля: линк ведут три части (линк — приём и снятие, сопряжение — ключи токена и возврат линка, смена
ключей — новые ключи каналом), и называют его службе хоста одним сборщиком с одними правилами.

`SlotLink` собирается из строки слота (или линка заявки без строки) при каждом шаге. Значения слота — из базы, а
служба хоста пишет их в конфиги AWG обеих сторон: строка не по форме (перевод строки в подсети дал бы конфигу
лишнюю строку) до службы хоста не доходит — `invalid{why: slot_row}`. База — не только свои записи: её приносит и
восстановление копии.

`endpoint_host` — собственный адрес сервера (`configs.own_host`: `network.self_host`, иначе адрес для
пользователей) живым значением на момент вызова: после правки адреса конфиг шлюзовой стороны не несёт прежний до
перезапуска агента; не задан или длиннее имени хоста — служба хоста возьмёт первый глобальный адрес интерфейса.
`keepalive` — тем же значением, что у пиров устройств (`configs.keepalive`); не по форме — умолчание службы хоста.
Подсети соседей по связи подсетей (префиксы, как в документе шлюзу) — приёму линка (`nets`, прочитанные им) и
смене ключей (`peers`: новая шлюзовая сторона несёт их в `AllowedIPs`); линк заявки сопряжения их не знает, как и
в 4.2.0.

Шлюзовая сторона (`link.slot_side`) — секрет: из неё выводится ключ канала и в ней закрытый ключ шлюза; значения не
пишутся ни в журнал, ни в события, ни в отказы.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from typing import Any, Final, Sequence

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

_LINK_IF: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")     # имя интерфейса линка — как его принимает скрипт
_HOST_MAX: Final = 253
_KEEPALIVE: Final = re.compile(r"\d{1,5}(-\d{1,5})?")


def _bad(slot: int) -> ApiError:
    return ApiError("invalid", {"why": "slot_row", "slot": int(slot)})


def _neighbours(ctx: Ctx, slot: int) -> tuple[Net4, ...]:
    """Подсети соседей для смены ключей; не узнать — без них, строкой журнала: смена ключей важнее."""
    try:
        got = ctx.parts.lan.peer_lan_nets(SlotId(int(slot)))     # префиксы соседей, как в документе шлюзу
        return tuple(dict.fromkeys(Net4(str(n)) for n in got))[:NEIGHBOURS]
    except Exception as e:                                # noqa: BLE001 — соседей не узнать: линк без них
        log.warning("slots: подсети соседей слота %s для смены ключей не прочитаны: %s", slot, e)
        return ()


def slot_link(ctx: Ctx, slot: int, iface: str, port: int, cidr: str, *, peers: bool = False,
              nets: Sequence[str] | None = None) -> SlotLink:
    """Линк слота для шага службы хоста; строка не по форме (имя, подсеть, порт) — `invalid{why: slot_row}`.
    Подсети соседей: `nets` — уже прочитанные зовущим, как есть; `peers` — прочитать здесь (смена ключей); ни того,
    ни другого — без них."""
    try:
        net = ipaddress.IPv4Network(str(cidr))
    except ValueError:
        raise _bad(slot) from None
    if str(net) != str(cidr) or net.prefixlen > 30 or not 1 <= int(port) <= 65535 \
            or not _LINK_IF.fullmatch(str(iface)):
        raise _bad(slot)
    host = str(ctx.configs.own_host() or "").strip()
    keepalive = str(ctx.configs.keepalive() or "").strip()
    subnet = main_subnet(ctx)
    if nets is not None:
        got = tuple(Net4(str(n)) for n in nets)
    else:
        got = _neighbours(ctx, slot) if peers else ()
    return SlotLink(iface=IfName(iface), port=Port(int(port)), net=Net4(str(net)),
                    endpoint_host=host if host and len(host) <= _HOST_MAX else None,
                    keepalive=keepalive if _KEEPALIVE.fullmatch(keepalive) else None,
                    peer_lan_nets=got, client_subnet=None if subnet is None else Net4(subnet))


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
