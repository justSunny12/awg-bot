"""keep.py — копия настроек шлюза на сервере: хранение блока `gwkeep_N`, ответ на приветствие, приём `keep`.

Источник правды — шлюз: сервер блок только хранит. Новой установке (`keep_new`) сервер отдаёт всё, что у него
есть: в блоке есть настройки — `keep_back` (той же машине — `same`, применить ли, решает шлюз по своей чистоте и
отпечатку; другому устройству в слоте — `device`, применяется молча), нет — `keep_none`; счёт месяца линка едет в
обоих. Установке не новой — `keep_ok` с отпечатком блока (пусто — блока нет). Переносить ли настройки при замене устройства, решает человек при выдаче команды
(`join_issue`, `carry_keep`): «нет» снимает их верным кодом той же транзакцией, что меняет устройство слота
(`drop_settings`), — в блоке остаётся только счёт месяца линка, и новая установка получает `keep_none` с ним.
После восстановления сервера из резервной копии на приветствие — `keep_ok` с отпечатком блока, и шлюз, чьи
настройки другие, присылает свои. Блок снимается вместе со слотом и переживает замену устройства. В сессии
сопряжения и до первого полного старта шлюза полей `keep_*` в приветствии нет — копией не обмениваются.
Приветствие блок не пишет.

Блок: `{v, hash, at, got, agent, dev, items, traffic?}` — `at` — момент снятия по часам шлюза, `got` — момент
приёма по часам сервера, `dev` — открытый ключ устройства слота, от которого блок принят; блок без настроек —
`{traffic}`. Прочие ключи блока (прежние формы: 4.2 и сборки до 5.0.0) не читаются.
"""
from __future__ import annotations

import logging
from typing import Mapping

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import Keep, KeepBlock, SlotId
from awgbot.agent.wire.gwchan import keep as wkeep
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.kinds import Json, Message
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")

FIELDS = ("keep_new",)


def get(ctx: Ctx, slot: int) -> dict[str, Json]:
    return ctx.store.state.obj("gwkeep", int(slot))


def _items(raw: Json) -> dict[str, Json]:
    c = wkeep.clean(raw)
    return {"fw": dict(c.fw)}


def _traffic(raw: Json) -> dict[str, Json] | None:
    t = wkeep.traffic_clean(raw)
    return None if t is None else {"month": t.month, "rx": t.rx, "tx": t.tx}


def _moment(ctx: Ctx, raw: Json) -> Moment | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return ctx.clock.moment(ctx.clock.parse(raw))
    except ValueError:
        return None


def _at(ctx: Ctx, b: Mapping[str, Json]) -> Moment:
    """Момент блока для слова: снятия по часам шлюза, не разобрать — приёма, нет и его — сейчас."""
    return _moment(ctx, b.get("at")) or _moment(ctx, b.get("got")) or ctx.clock.moment()


def save(ctx: Ctx, slot: int, block: Mapping[str, Json]) -> None:
    """Блок слота — своей записью (сервер его событием не называет)."""
    if ctx.store.rows.get(int(slot)) is None:
        return
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(int(slot)) is None:
            return
        ctx.store.state.put_json("gwkeep", dict(block), int(slot))


def _pubs(ctx: Ctx, device: int) -> set[str]:
    """Ключи машины слота: устройство и, в окне переезда профилей, вторая запись пары (у одной машины два ключа)."""
    pair = {int(d.id) for d in ctx.devices.pair(DeviceId(int(device)))} or {int(device)}
    return {str(w.public_key) for w in ctx.devices.wire() if int(w.device) in pair}


def device_pub(ctx: Ctx, slot: int) -> str:
    row = ctx.store.rows.get(int(slot))
    if row is None:
        return ""
    return next((str(w.public_key) for w in ctx.devices.wire() if int(w.device) == row.device), "")


def same_device(ctx: Ctx, slot: int, dev_pub: str) -> bool:
    row = ctx.store.rows.get(int(slot))
    return bool(dev_pub) and row is not None and dev_pub in _pubs(ctx, row.device)


def hello(ctx: Ctx, slot: int, hello_msg: Message) -> list[Out]:
    """Ответ на поле `keep_new` приветствия: вернуть ли блок и как. Поля нет — копией не обмениваются. Шлюз своё
    не шлёт, пока не получит этот ответ."""
    body = hello_msg.body
    if not any(k in body for k in FIELDS):
        return []
    b = get(ctx, slot)
    keep_new = body.get("keep_new") is True
    traffic = _traffic(b.get("traffic"))                  # расход места, а не настройка: переносится всегда
    items_ok = isinstance(b.get("items"), dict) and bool(b.get("hash"))
    if keep_new and items_ok:
        same = same_device(ctx, slot, str(b.get("dev") or ""))
        at = _at(ctx, b)
        back: dict[str, Json] = {"why": "same" if same else "device", "hash": str(b.get("hash")), "at": at,
                                 "items": _items(b.get("items"))}
        if traffic is not None:
            back["traffic"] = traffic
        return [("keep_back", back)]
    if keep_new:
        return [("keep_none", {} if traffic is None else {"traffic": traffic})]
    return [("keep_ok", {"hash": str(b.get("hash") or "")})]


def take(ctx: Ctx, slot: int, msg: Message, agent: str) -> list[Out]:
    """Блок от шлюза: сохранить (`got` — по часам сервера, `dev` — ключ устройства слота). Ответ — `keep_ok` с
    отпечатком сохранённого."""
    body = msg.body
    items = wkeep.clean(body.get("items"))
    digest = wkeep.print_(items)
    prev = get(ctx, slot)
    traffic = _traffic(body.get("traffic")) or _traffic(prev.get("traffic"))
    block: dict[str, Json] = {"v": wkeep.V, "hash": digest, "at": str(body.get("at") or "")[:40],
                              "got": str(ctx.clock.moment()), "agent": agent[:32], "dev": device_pub(ctx, slot),
                              "items": _items(body.get("items"))}
    if traffic is not None:
        block["traffic"] = traffic
    save(ctx, slot, block)
    if prev.get("hash") != digest:
        log.info("slots: слот %s прислал копию настроек (%s)", slot, digest)
    return [("keep_ok", {"hash": digest})]


def device_moved(ctx: Ctx, slot: int, old_pub: str, new_pub: str) -> None:
    """Финал переезда: слот перешёл к двойнику — блок помечается новым ключом той же машины (иначе следующая
    установка выглядела бы «другим устройством»)."""
    b = get(ctx, slot)
    if b and b.get("dev") == old_pub and new_pub:
        b["dev"] = new_pub
        save(ctx, slot, b)


def drop_settings(ctx: Ctx, slot: int) -> None:
    """Замена устройства без переноса настроек (верный код, `carry_keep = false`) — в транзакции зовущего: в блоке
    остаётся только счёт месяца линка; счёта нет — ключ прочь."""
    traffic = get(ctx, slot).get("traffic")
    if isinstance(traffic, dict):
        ctx.store.state.put_json("gwkeep", {"traffic": traffic}, int(slot))
    else:
        ctx.store.state.drop("gwkeep", int(slot))


def read(ctx: Ctx, slot: int) -> Keep:
    """Копия настроек: сохранена (`at` — момент снятия) или нет."""
    b = get(ctx, slot)
    at = _moment(ctx, b.get("at"))
    if b.get("hash") and at is not None:
        return Keep(slot=SlotId(slot), state="saved", at=at)
    return Keep(slot=SlotId(slot), state="none", at=None)


def block_of(ctx: Ctx, slot: int) -> KeepBlock | None:
    """Отпечаток, момент снятия (по часам шлюза; не разобрать — момент приёма) и ключ устройства, от которого
    принят блок; блока нет — `None`."""
    b = get(ctx, slot)
    digest = wlink.clean_hex(b.get("hash"), 16)
    at = _moment(ctx, b.get("at")) or _moment(ctx, b.get("got"))
    if not digest or at is None:
        return None
    return KeepBlock(hash=Print(digest), at=at, device_pub=str(b.get("dev") or "")[:64])


__all__ = ["FIELDS", "block_of", "device_moved", "device_pub", "drop_settings", "get", "hello", "read", "same_device",
           "save", "take"]
