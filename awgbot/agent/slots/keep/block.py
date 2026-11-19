"""block.py — копия настроек шлюза на сервере: хранение блока `gwkeep_N`, ответ на приветствие, приём `keep`.

Источник правды — шлюз: сервер блок только хранит. Обратно — в трёх случаях: новая установка той же машины
(молча — решает шлюз по своей чистоте), другое устройство в слоте (вопросом), восстановление сервера из резервной
копии (вопросом, без счётчиков месяца: расход живого шлюза — его). Блок снимается вместе со слотом и переживает
замену устройства. В сессии сопряжения и до первого полного старта шлюза полей `keep_*` в приветствии нет — копией
не обмениваются.

Блок: `{v, hash, at, got, agent, dev, items, traffic?, asked?, offer?, offer_from?}` — `at` — момент снятия по
часам шлюза, `got` — момент приёма по часам сервера, `dev` — открытый ключ устройства слота, от которого блок
принят; `asked` — какой вопрос шлюзу задан (`same` — та же машина не с чистого листа, `device`, `restore`);
`offer = "restore"` и `offer_from` (момент копии) кладёт восстановление копии сервера — «предложить шлюзу
блок из копии». Вопрос шлюзу без бота — событием (`answer_awaited{keep}`) одной записью с блоком.
"""
from __future__ import annotations

import logging
from typing import Mapping

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots import _awaited as awaited
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import Keep, KeepBlock, Print, SlotId
from awgbot.agent.wire.gwchan import keep as wkeep
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.agent.wire.gwchan.kinds import Json, Message
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")

FIELDS = ("keep_hash", "keep_new", "keep_fresh")


def get(ctx: Ctx, slot: int) -> dict[str, Json]:
    return ctx.store.state.obj("gwkeep", int(slot))


def _items(raw: Json) -> dict[str, Json]:
    c = wkeep.clean(raw)
    return {"conf": dict(c.conf), "fw": dict(c.fw), "mail": dict(c.mail) if c.mail is not None else None}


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
    """Блок слота — и вопрос о нём шлюзу без бота: вопрос поставлен или сменился — одно событие, снят — ждущее
    прочь; той же записью, что блок. Отметка «сказано» — сам вопрос в блоке: повтор приветствия с тем же вопросом
    молчит."""
    row = ctx.store.rows.get(int(slot))
    if row is None:
        return
    was = str(get(ctx, slot).get("asked") or "")
    now = str(block.get("asked") or "")
    speak = bool(now) and now != was and awaited.no_bot(ctx, slot, ctx.store.state.snap(int(slot)))
    ref = _slot.ref(slot, _slot.device_name(ctx, row.device)) if speak else {}
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(int(slot)) is None:
            return
        ctx.store.state.put_json("gwkeep", dict(block), int(slot))
        if now != was:
            awaited.withdraw_answers(ctx.events, int(slot), ("keep",))
            if speak:
                awaited.say_answer(ctx.events, "keep", ref)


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
    """Ответ на поля `keep_*` приветствия: вернуть ли блок и как. Нет полей — копией не обмениваются. Шлюз своё
    не шлёт, пока не получит этот ответ."""
    body = hello_msg.body
    if not any(k in body for k in FIELDS):
        return []
    b = get(ctx, slot)
    have = wlink.clean_hex(body.get("keep_hash"), 16)
    keep_new, keep_fresh = body.get("keep_new") is True, body.get("keep_fresh") is True
    items_ok = isinstance(b.get("items"), dict) and bool(b.get("hash"))
    if items_ok and b.get("offer") == "restore":
        if have and have == b.get("hash"):
            for k in ("offer", "offer_from", "asked"):
                b.pop(k, None)
            save(ctx, slot, b)
            return [("keep_ok", {"hash": have})]
        b["asked"] = "restore"
        save(ctx, slot, b)
        at = _at(ctx, b)
        dev = str(b.get("dev") or "")
        out: dict[str, Json] = {"why": "restore", "hash": str(b.get("hash")), "at": at,
                                "from": _moment(ctx, b.get("offer_from")) or at, "items": _items(b.get("items")),
                                "other": bool(dev and device_pub(ctx, slot) and not same_device(ctx, slot, dev))}
        return [("keep_back", out)]
    if keep_new and items_ok:
        same = same_device(ctx, slot, str(b.get("dev") or ""))
        if same and have == b.get("hash"):
            return [("keep_ok", {"hash": have})]
        at = _at(ctx, b)
        back: dict[str, Json] = {"why": "same" if same else "device", "hash": str(b.get("hash")), "at": at,
                                 "from": at, "items": _items(b.get("items"))}
        traffic = _traffic(b.get("traffic"))
        if traffic is not None:
            back["traffic"] = traffic                     # расход места, а не настройка: переносится сразу
        if not (same and keep_fresh):
            b["asked"] = str(back["why"])
            save(ctx, slot, b)
        return [("keep_back", back)]
    if keep_new:
        return [("keep_none", {})]
    return [("keep_ok", {"hash": str(b.get("hash") or "")})]


def take(ctx: Ctx, slot: int, msg: Message, agent: str) -> list[Out]:
    """Блок от шлюза: сохранить (`got` — по часам сервера, `dev` — ключ устройства слота), снять вопрос и
    предложение. Ответ — `keep_ok` с отпечатком сохранённого."""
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


def read(ctx: Ctx, slot: int) -> Keep:
    """Копия настроек и что с ней: вопрос задан (после восстановления — `restore`, другое устройство — `device`;
    та же машина не с чистого листа — вопрос без вида), сохранена, нет."""
    b = get(ctx, slot)
    at = _moment(ctx, b.get("at"))
    asked = str(b.get("asked") or "")
    if asked or b.get("offer") == "restore":
        kind = "restore" if b.get("offer") == "restore" else asked
        return Keep(slot=SlotId(slot), state="asked", at=at,
                    asked="restore" if kind == "restore" else "device" if kind == "device" else "")
    if b.get("hash") and at is not None:
        return Keep(slot=SlotId(slot), state="saved", at=at, asked="")
    return Keep(slot=SlotId(slot), state="none", at=None, asked="")


def block_of(ctx: Ctx, slot: int) -> KeepBlock | None:
    """Отпечаток, момент снятия (по часам шлюза; не разобрать — момент приёма) и ключ устройства, от которого
    принят блок; блока нет — `None`."""
    b = get(ctx, slot)
    digest = wlink.clean_hex(b.get("hash"), 16)
    at = _moment(ctx, b.get("at")) or _moment(ctx, b.get("got"))
    if not digest or at is None:
        return None
    return KeepBlock(hash=Print(digest), at=at, device_pub=str(b.get("dev") or "")[:64])


__all__ = ["FIELDS", "block_of", "device_moved", "device_pub", "get", "hello", "read", "same_device", "save", "take"]
