"""_wait.py — после восстановления ждём выхода шлюзов на связь (факт, не отметка).

Ожидание — ключ `restore_wait` {"at", "empty", "slots": {номер: {name, label, link_if}}}: слоты, к которым
копия применена. Слот, чей канал уже на связи к началу ожидания, — сразу «на связи». Такт
`backups.restore_wait` (будится коммитом слотов) сверяет каналы: вышел на связь — событие один раз и слот
из ожидания прочь; за срок не вышли — по событию на слот (пустой сервер — свой путь вернуть шлюз), и
ожидание снимается. Имя и подпись шлюза в событии — по слоту сейчас; слот снят после копии — из итога
восстановления и без ссылки на карточку (`removed`).
"""
from __future__ import annotations

from typing import Any, Final, Mapping

from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import RestoreMerge
from awgbot.agent.backups.store import WAIT
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError

LIMIT_S: Final = 15 * 60                   # сколько ждать выхода шлюза на связь после восстановления


def _gw(ctx: Ctx, slot: int, rec: Mapping[str, Any]) -> dict[str, Any]:
    try:
        s = ctx.slots.get(slot)
        return {"slot": {"id": int(slot), "name": str(s.name)}, "label": str(s.label), "removed": False}
    except ApiError:
        return {"slot": {"id": int(slot), "name": str(rec.get("name") or "")}, "label": str(rec.get("label") or ""),
                "removed": True}


def _online(ctx: Ctx, slot: int) -> bool:
    try:
        return bool(ctx.slots.channel(slot).online)
    except ApiError:
        return False


Ahead = tuple[dict[str, dict[str, str]], list[tuple[int, dict[str, str]]]]


def ahead(ctx: Ctx, merge: RestoreMerge) -> Ahead:
    """Чтения до записи ожидания: слоты, которых ждать, и слоты уже на связи."""
    slots: dict[str, dict[str, str]] = {}
    back: list[tuple[int, dict[str, str]]] = []
    for s in merge.slots:
        if s.case == "removed":
            continue
        rec = {"name": s.name, "label": s.label, "link_if": s.link_if}
        if _online(ctx, s.slot):
            back.append((s.slot, rec))
        else:
            slots[str(s.slot)] = rec
    return slots, back


def put(ctx: Ctx, merge: RestoreMerge, got: Ahead) -> None:
    """Итог восстановления сказан: по каждому слоту, к которому копия применена, ждём шлюз. Пишет в транзакции
    вызывающего — с событием итога и снятием маркера."""
    slots, back = got
    if not slots and not back and not ctx.store.get(WAIT):
        return
    ctx.store.put_json(WAIT, {"at": ctx.clock.moment(), "empty": bool(merge.empty), "slots": slots}
                       if slots else None)
    for n, rec in back:
        ctx.events.emit(ev.evt_backup_gateway_back, "", _gw(ctx, n, rec))


def tick(ctx: Ctx) -> None:
    w = ctx.store.get_json(WAIT)
    if not isinstance(w.get("slots"), dict):
        return                                         # ждать некого — без замка
    online = {n for n in w["slots"] if _online(ctx, int(n))}
    try:
        late = ctx.clock.now().timestamp() - ctx.clock.parse(str(w.get("at"))).timestamp() >= LIMIT_S
    except ValueError:
        late = True
    if not online and not late:
        return
    with ctx.store.tx(immediate=True):
        w = ctx.store.get_json(WAIT)
        slots = w.get("slots")
        if not isinstance(slots, dict):
            return
        for n in sorted(online & set(slots), key=int):
            ctx.events.emit(ev.evt_backup_gateway_back, "", _gw(ctx, int(n), slots.pop(n)))
        if late:
            for n, rec in sorted(slots.items(), key=lambda x: int(x[0])):
                _not_back(ctx, int(n), rec, bool(w.get("empty")))
            slots = {}
        ctx.store.put_json(WAIT, {**w, "slots": slots} if slots else None)


def _not_back(ctx: Ctx, slot: int, rec: Mapping[str, Any], empty: bool) -> None:
    fields = _gw(ctx, slot, rec)
    if rec.get("link_if"):
        fields["iface"] = str(rec["link_if"])
    if empty:
        ctx.events.emit(ev.evt_backup_gateway_not_back, "empty_server", fields)
        return
    try:
        fields["no_bot"] = bool(ctx.slots.channel(slot).no_bot)
    except ApiError:
        fields["no_bot"] = False
    ctx.events.emit(ev.evt_backup_gateway_not_back, "same_link", fields)


__all__ = ["Ahead", "LIMIT_S", "ahead", "put", "tick"]
