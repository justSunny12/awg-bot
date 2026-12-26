"""retry.py — повтор доставки после поломки на шлюзе: когда просить сервер прислать снова.

Сервер за сессию одно и то же второй раз не шлёт. Отказ применения из-за поломки на шлюзе чинят руками или снимает
событие на шлюзе, и после этого шлюз ждал бы переподключения канала. Поэтому часть, у которой доставка не
применилась, отмечает поломку (`retry_note`), а свой такт спрашивает, пора ли просить повтор (`retry_due`):

- поломка записи (`no_space`, `read_only`, `io`) — её чинят руками: просить, когда отказ стоит дольше
  `RETRY_AFTER_S` и с прошлой просьбы прошло столько же;
- обвязка выставлена не целиком и нет помощника (`old_plumbing`, `no_helper`) снимаются событием на шлюзе
  (обвязка встала, файлы легли): часть спрашивает, только когда это событие наступило, и просьба идёт сразу, не
  дожидаясь срока от отказа, — дальше не чаще `RETRY_AFTER_S`.

Отказ по содержимому повтором не лечится и сюда не попадает: просьба раз в десять минут была бы маячком в туннеле.
Поломки — в базе (`st_gw_channel.retry`: доставка → код и момент отказа); моменты просьб — в памяти процесса
(`retry_due` — чтение и в базу не пишет): после перезапуска первая просьба может прийти сразу.
"""
from __future__ import annotations

from typing import Final, cast

from awgbot.agent.gw.channel._ctx import Ctx
from awgbot.agent.gw.channel.model import RETRY_AFTER_S, Broken, Delivery
from awgbot.agent.wire.gwchan.kinds import Json

BY_HAND: Final[frozenset[Broken]] = frozenset({"no_space", "read_only", "io"})
BROKEN: Final[frozenset[str]] = frozenset({"no_space", "read_only", "io", "old_plumbing", "no_helper"})


def note(ctx: Ctx, delivery: Delivery, broken: Broken) -> None:
    store = ctx.store
    with store.tx():
        cur = store.retry()
        was = cur.get(delivery)
        if not broken:
            if delivery not in cur:
                return
            cur.pop(delivery)
        elif isinstance(was, dict) and was.get("broken") == broken:
            return                                          # тот же отказ: момент отказа остаётся
        else:
            cur[delivery] = {"broken": broken, "since": ctx.clock.moment()}
        store.retry_put(cur)
    with ctx.live.lock:
        ctx.live.asked.pop(delivery, None)


def due(ctx: Ctx, delivery: Delivery) -> bool:
    rec = ctx.store.retry().get(delivery)
    if not isinstance(rec, dict):
        return False
    broken = rec.get("broken")
    if not isinstance(broken, str) or broken not in BROKEN:
        return False
    # момент отказа позже часов (их перевели назад) просьбу не держит; прошлая просьба — монотонными часами
    if cast(Broken, broken) in BY_HAND and 0 <= ctx.clock.now().timestamp() - _since(ctx, rec.get("since")) < RETRY_AFTER_S:
        return False
    now = ctx.monotonic()
    with ctx.live.lock:
        asked = ctx.live.asked.get(delivery)
        if asked is not None and now - asked < RETRY_AFTER_S:
            return False
        ctx.live.asked[delivery] = now
    return True


def _since(ctx: Ctx, raw: Json) -> float:
    """Момент отказа; не читается — «только что» (срок, который нельзя прочитать, просьбу не торопит)."""
    if not isinstance(raw, str):
        return ctx.clock.now().timestamp()
    try:
        return ctx.clock.parse(raw).timestamp()
    except ValueError:
        return ctx.clock.now().timestamp()


__all__ = ["BROKEN", "BY_HAND", "due", "note"]
