"""take.py — снимок состояния шлюза: приём `snap` и `delta`, разрыв нумерации, непрочитанное на шлюзе.

Дельта накладывается на хранимый снимок, а не заменяет его: по каналу едет только разница (`null` — поле исчезло),
и хранить её отдельно значило бы держать два источника одной картинки. `rev` дельты — следующий за принятым;
разрыв (дельта потерялась, пришла не по порядку, снимка ещё не было) — `ask{snap}`: шлюз шлёт полный и счёт идёт
заново. Нумерация живёт в сессии (её снимает закрытие сессии).

Время — два, намеренно: возраст снимка считается от момента приёма по часам сервера (`gwlink_snap_at_N`), время
отправки по часам шлюза (`gwlink_snap_ts_N`) — справочно, для расхождения часов. Шлюз без часов реального времени,
поднявшийся раньше сети, нарисовал бы «состояние два часа назад» у свежего снимка.

Вместе со снимком (одной записью): подстановка адреса сервера по полю `srv_ep` и непрочитанное на шлюзе (`attn`):
стало больше нуля — одно событие с числом, вернулось к нулю или поля нет — ждущее снято, рост числа второго
события не даёт (шлюз шлёт поле, пока своего канала нет: до «Запустить» или пока бот не работает).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Mapping

from awgbot.agent.slots import _awaited as awaited
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import SlotId
from awgbot.agent.slots.snapshot import srvep
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan import snapshot as wsnap
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.snapshot import Snapshot

log = logging.getLogger("awgbot.agent.slots")


def _apply(stored: Mapping[str, Json], patch: Mapping[str, Json]) -> dict[str, Json]:
    out = dict(stored)
    for key, val in patch.items():
        if key == "rev":
            continue
        if val is None:
            out.pop(key, None)
        else:
            out[key] = val
    return out


def take(ctx: Ctx, resolver: srvep.Resolver, row: SlotRow, body: Mapping[str, Json], full: bool) -> bool:
    """Принять снимок или дельту. `False` — разрыв нумерации: позвавший просит полный снимок."""
    slot = row.id
    rev_raw = body.get("rev")
    rev = rev_raw if isinstance(rev_raw, int) and not isinstance(rev_raw, bool) else 0
    patch = wsnap.sanitize(dict(body))
    stored: dict[str, Json]
    if full:
        stored = {k: v for k, v in patch.items() if v is not None}
    else:
        have_raw = ctx.store.state.text("gwlink_snap_rev", slot) or ""
        have = int(have_raw) if have_raw.isdigit() else 0
        if not have or rev != have + 1:
            log.info("slots: слот %s — разрыв нумерации снимка (было %s, пришло %s)", slot, have, rev)
            return False
        before = ctx.store.state.snap_stored(slot)
        if not before:
            return False
        stored = _apply(before, patch)
    snap = wsnap.of(stored)
    seen = srvep.judge(ctx, resolver, snap)               # имя собственного адреса — до записи
    ts = body.get("ts")
    sent_at = _sent_at(ctx, ts)
    n = awaited.attn(snap)
    ref = _slot.ref(slot, _slot.device_name(ctx, row.device)) if n else {}
    now = ctx.clock.moment()
    # снимок, момент приёма, время отправки и номер дельты — счётчики (реестр владения): такты-подписчики снимок не
    # читают — его получают прямым вызовом приёма документ, записи соседей и верхние модули канала; по делу будят
    # только смена подстановки адреса сервера и событие о ждущих уведомлениях (данные — в той же транзакции)
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(slot) is None:
            return True                                   # слот сняли при живой сессии: снимок прежнего не нужен
        if _news(ctx.store.state.snap_stored(slot), stored):
            ctx.store.state.snap_put(slot, stored)
        ctx.store.state.put("gwlink_snap_rev", str(rev) if rev else "", slot)
        ctx.store.state.put("gwlink_snap_at", str(now), slot)
        ctx.store.state.put("gwlink_snap_ts", sent_at, slot)
        _unread(ctx, slot, n, ref, awaited.down(snap))
        if seen is not None:
            srvep.put(ctx, slot, seen, str(now))
    return True


def _news(before: Mapping[str, Json], after: Mapping[str, Json]) -> bool:
    """Есть ли в снимке новое помимо времени отправки: `ts` меняется в каждом слове и лежит ещё и отдельным ключом
    (`gwlink_snap_ts_N`) — снимок, где сменилось только оно, не переписывается."""
    return {k: v for k, v in before.items() if k != "ts"} != {k: v for k, v in after.items() if k != "ts"}


def _sent_at(ctx: Ctx, ts: Json) -> str:
    """Время отправки по часам шлюза строкой хранения (unix-число конверта); нет или не разобрать — пусто."""
    if isinstance(ts, bool) or not isinstance(ts, (int, str)) or not str(ts).isdigit():
        return ""
    try:
        return str(ctx.clock.moment(datetime.fromtimestamp(int(ts), tz=timezone.utc)))
    except (OverflowError, OSError, ValueError):
        return ""


def _unread(ctx: Ctx, slot: int, n: int, ref: Mapping[str, object], bot_down: bool) -> None:
    told = ctx.store.state.text("gwlink_unread_told", slot) or ""
    if not n:
        if told:
            ctx.store.state.drop("gwlink_unread_told", slot)
            awaited.withdraw_unread(ctx.events, slot)
        return
    if told:
        return
    ctx.store.state.put("gwlink_unread_told", str(n), slot)
    awaited.say_unread(ctx.events, ref, n, bot_down=bot_down)


def riders(ctx: Ctx, slot: int, snap: Snapshot) -> None:
    """Принятый снимок — верхним модулям, чьи слова возит канал."""
    try:
        ups = ctx.riders.get()
    except Exception as e:                                # noqa: BLE001 — сборка без верхних: снимок только у слотов
        if ctx.live.tell_once(f"gw_riders:{e}"):
            log.warning("slots: верхние модули канала не привязаны: %s", e)
        return
    for up in ups:
        try:
            up.snapshot(SlotId(slot), snap)
        except Exception as e:                            # noqa: BLE001 — один верхний не роняет прочих
            log.warning("slots: снимок слота %s — модуль %s: %s", slot, up.family, e)


__all__ = ["riders", "take"]
