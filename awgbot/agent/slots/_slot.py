"""_slot.py — слот как запись: строка → `Slot`, линк обвязки и «первый слот», пригодность, подпись, отказы.

Имя слота — имя его устройства (запись пары переезда — та, на которой стоит слот); не прочиталось — пусто:
назовёт показ. Пригоден — нет состояния «чужая линия» (`gwlink_line_N`). В замене — открыта заявка вида
`replace` или `same`, пока ключи не зафиксированы (стадия сопряжения): слот вне VPN-транзита (так и 4.2.0).

Тревога «шлюз молчит» (`channel/silent.py`) — нить `silent_thread` одна на слот; устройство слота сменилось кодом —
`device_gone`: ключи о стоящем на шлюзе (с ними отметка «сказано») и нить — той же транзакцией вызывающего.

«Первый слот» — тот, чей линк — линк обвязки маршрутизации (`app.routing.gw_interface`, `base_link`): так выбирал
и 4.2.0 (линк слота 1 — линк обвязки). Его линк при снятии остаётся на новых ключах, прочие снимаются.
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Final, Mapping

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import GW_INTERFACE, NO_SLOT, Slot, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import IfName, Moment, Net4

log = logging.getLogger("awgbot.agent.slots")

LABEL_KEEP = 20                        # подпись режется до стольких знаков (как в 4.2.0; договор вмещает 32)
_NO_LABEL = ("-", "—")                  # такая подпись — «убрать подпись»
CONF: Final = "conf"                    # файл настроек линка обвязки не записан


def no_slot() -> ApiError:
    return ApiError("failed", {"why": NO_SLOT})


# имя линка слота — то же правило, что у действий линка слота в службе хоста: иное имя она не примет
LINK_FORM: Final = re.compile(r"awglink[A-Za-z0-9_.-]{0,8}")


def _base_form(raw: object) -> str | None:
    got = str(raw or "").strip()
    return got or None


def base_link(ctx: Ctx) -> str | None:
    """Линк обвязки маршрутизации (линк первого слота); пусто в настройках — слоты не развёрнуты."""
    return _base_form(ctx.conf.get(GW_INTERFACE))


def base_link_put(ctx: Ctx, link: str) -> None:
    """Записать линк обвязки. Принимается только то, что чтение вернуло бы как есть, что примет настройка
    на следующем старте (значение, отвергнутое при старте, оставило бы слоты неразвёрнутыми без следа) и что
    примут действия линка слота в службе хоста (`awglink` и до 8 знаков)."""
    limit = GW_INTERFACE.limits.max
    if not isinstance(link, str) or _base_form(link) != link or (limit is not None and len(link) > limit) \
            or LINK_FORM.fullmatch(link) is None:
        raise invalid("$.link", "shape")
    if base_link(ctx) == link:
        return
    try:
        ctx.conf.put(GW_INTERFACE, link)
    except OSError as e:
        raise ApiError("failed", {"why": CONF, "os": str(e.strerror or e)[:64]}) from None
    log.info("slots: линк обвязки маршрутизации — %s", link)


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
    from awgbot.agent.slots.join._rec import PAIRING        # здесь: `_rec` сам импортирует этот модуль
    head = ctx.store.state.join_head(int(slot))
    return head is not None and head.kind in ("replace", "same") and head.state in PAIRING


def pairing(ctx: Ctx, slot: int) -> bool:
    """Идёт сопряжение слота любого вида (новое устройство, замена, повтор того же): ключи ещё не зафиксированы."""
    from awgbot.agent.slots.join._rec import PAIRING        # здесь: `_rec` сам импортирует этот модуль
    head = ctx.store.state.join_head(int(slot))
    return head is not None and head.state in PAIRING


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
                label=row.label[:32], link=IfName(row.link_if), lan_mode=row.lan_mode,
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


def silent_thread(slot: int) -> str | None:
    """Нить тревоги «шлюз молчит» и её отбоя у слота (одна на оба вида молчания)."""
    tpl = events_load.catalog()[ev.evt_gateway_silent].resolved("link").thread
    return None if tpl is None else tpl.key({"slot": {"id": int(slot)}}, "link")


def silent_withdraw(ctx: Ctx, slot: int) -> None:
    t = silent_thread(slot)
    if t:
        ctx.events.withdraw(t)


def device_gone(ctx: Ctx, slot: int) -> None:
    """Устройство слота сменилось (код замены или повтора, возврат прежнего): ключи о стоящем на шлюзе — прочь, с
    ними отметка «сказано», и нить её тревоги — в транзакции вызывающего. Нить без отметки висела бы без отбоя:
    отбой говорится только после отметки."""
    ctx.store.state.forget_device(slot)
    silent_withdraw(ctx, slot)


__all__ = ["CONF", "LABEL_KEEP", "base_link", "base_link_put", "device_gone", "device_name", "device_names", "first",
           "label_norm", "later", "link_name", "no_slot", "pairing", "ref", "ref_of", "replacing", "row_of",
           "silent_thread", "silent_withdraw", "to_slot", "usable"]
