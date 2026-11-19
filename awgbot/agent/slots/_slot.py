"""_slot.py — слот как запись: строка → `Slot`, линк обвязки и «первый слот», пригодность, подпись, отказы.

Имя слота — имя его устройства (запись пары переезда — та, на которой стоит слот); не прочиталось — пусто:
назовёт показ. Пригоден — нет состояния «чужая линия» (`gwlink_line_N`). Заменяет устройство — открыта заявка
вида `replace`.

«Первый слот» — тот, чей линк — линк обвязки маршрутизации (`app.routing.gw_interface`, `base_link`): так выбирал
и 4.2.0 (линк слота 1 — линк обвязки). Его линк при снятии остаётся на новых ключах, прочие снимаются.
"""
from __future__ import annotations

import logging
from typing import Callable, Mapping

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import GW_INTERFACE, NO_SLOT, Slot, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment, Net4

log = logging.getLogger("awgbot.agent.slots")

LABEL_KEEP = 20                        # подпись режется до стольких знаков (как в 4.2.0; договор вмещает 32)
_NO_LABEL = ("-", "—")                  # такая подпись — «убрать подпись»


def no_slot() -> ApiError:
    return ApiError("failed", {"why": NO_SLOT})


def base_link(ctx: Ctx) -> str | None:
    """Линк обвязки маршрутизации (линк первого слота); пусто в настройках — слоты не развёрнуты."""
    got = str(ctx.conf.get(GW_INTERFACE) or "").strip()
    return got or None


def link_name(base: str, n: int) -> str:
    """Имя линка слота с номером `n`: первого — линк обвязки, прочих — `awglink<n>`."""
    return base if int(n) == 1 else f"awglink{int(n)}"


def first(ctx: Ctx, row: SlotRow) -> bool:
    base = base_link(ctx)
    return base is not None and row.link_if == base


def row_of(ctx: Ctx, slot: int) -> SlotRow:
    """Строка слота; нет — `failed{no_slot}`."""
    row = ctx.store.rows.get(int(slot))
    if row is None:
        raise no_slot()
    return row


def usable(ctx: Ctx, slot: int) -> bool:
    return ctx.store.state.line(int(slot)) is None


def replacing(ctx: Ctx, slot: int) -> bool:
    head = ctx.store.state.join_head(int(slot))
    return head is not None and head.kind == "replace"


def label_norm(text: str) -> str:
    """Подпись, как её прислал человек: пробелы схлопнуты, не длиннее `LABEL_KEEP`, «-» и «—» — без подписи."""
    got = " ".join(str(text).split())[:LABEL_KEEP].strip()
    return "" if got in _NO_LABEL else got


def device_names(ctx: Ctx) -> dict[int, str]:
    """Имена всех записей устройств одной пачкой (у пары переезда — у каждой записи своё)."""
    return {int(d.id): str(d.name) for d in ctx.devices.all()}


def device_name(ctx: Ctx, device: int) -> str:
    try:
        return str(ctx.devices.get(DeviceId(int(device))).name)
    except ApiError:
        return ""


def to_slot(ctx: Ctx, row: SlotRow, names: Mapping[int, str]) -> Slot:
    return Slot(id=SlotId(row.id), device=DeviceId(row.device), name=str(names.get(row.device, ""))[:64],
                label=row.label[:32], link=IfName(row.link_if), preferred=row.preferred, lan_mode=row.lan_mode,
                lan_subnets=[Net4(n) for n in row.lan_subnets], replacing=replacing(ctx, row.id),
                usable=usable(ctx, row.id), created_at=Moment(row.created_at))


def later(what: str, step: Callable[[], object]) -> None:
    """Шаг после коммита записи слота (доставка, таблицы, сессии): отказ — строка журнала, а не отказ операции —
    записанное остаётся, сверку доведут такты."""
    try:
        step()
    except Exception as e:                                # noqa: BLE001 — записанное назад не берётся
        log.warning("slots: после записи слота — %s: %s", what, e)


def ref(slot: int, name: str) -> dict[str, object]:
    """Слот полем события (вид ссылки `slot` каталога): номер и имя на момент выпуска."""
    return {"id": int(slot), "name": str(name)[:64]}


def ref_of(ctx: Ctx, slot: int) -> dict[str, object]:
    """Слот полем события по его строке: имя — имя устройства; строки нет или имя не прочиталось — пусто."""
    row = ctx.store.rows.get(int(slot))
    return ref(slot, device_name(ctx, row.device) if row is not None else "")


__all__ = ["LABEL_KEEP", "base_link", "device_name", "device_names", "first", "label_norm", "later", "link_name",
           "no_slot", "ref", "ref_of", "replacing", "row_of", "to_slot", "usable"]
