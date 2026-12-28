"""skew.py — расхождение часов шлюза и сервера: измеряется каждым словом шлюза, пишется, когда заметно изменилось.

Момент отправки по часам шлюза (`ts`) несёт конверт каждого слова, поэтому расхождение не ждёт перемен в снимке:
тихий шлюз раз в несколько минут шлёт пробу `ping`, а перевод своих часов называет дельтой ближайшего такта снимка
(`gw/channel/push.py`). Перевод часов сервера шлюз не видит — его замечает такт живости и просит снимок (`ask`).

Измеренное — расхождение минус время в пути, поэтому:
- вышло больше прежнего — часы шлюза ушли вперёд: доставка так не искажает, пишется сразу;
- вышло меньше — либо часы ушли назад, либо слово долго ехало (потери на линке, занятый разбор слов). Сервер просит
  снимок и засекает время: ответ собран после просьбы, и в пути он был не дольше её срока. Меньше прежнего и с этой
  поправкой — часы ушли назад; иначе разницу объясняет доставка, и не пишется ничего;
- приветствие верно в обе стороны: шлюз пишет его сразу после соединения и ждёт ответа не дольше `FIRST_LINE_S`.

Сравнение идёт с памятью сессии, в базу — только перемена от `NEWS_S`: в покое слова записей не дают. Запись —
счётчик: тактов она не будит. Шлюз не на связи — остаётся последнее известное.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping, Sequence

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.channel.session import Sess
from awgbot.agent.wire.gwchan.kinds import Json

log = logging.getLogger("awgbot.agent.slots")

SKEW_S: Final = 120                     # с — расхождение меньше — не показывается
NEWS_S: Final = 10                      # с — перемена меньше — не новость: ни записи, ни просьбы
TS_MAX: Final = 253_402_300_800         # начало года 10000: дальше — не момент


def ahead(raw: Mapping[str, Json], at: float) -> int | None:
    """Часы шлюза минус часы сервера по слову, принятому в момент `at`, с; момента в конверте нет — `None`."""
    ts = raw.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, int) or not 0 < ts < TS_MAX:
        return None
    return ts - int(at)


def opened(ctx: Ctx, sess: Sess) -> None:
    """Сессия записана: прежнее — из базы, нынешнее — из приветствия (`Sess.ahead`)."""
    sess.skew = _stored(ctx, sess.slot) or 0
    if sess.ahead is not None and abs(sess.ahead - sess.skew) >= NEWS_S:
        _put(ctx, sess, sess.ahead)


def heard(ctx: Ctx, sess: Sess, raw: Mapping[str, Json]) -> Sequence[Out]:
    """Слово шлюза принято; ответ — слова ему (просьба о снимке, когда словом не доказать перевода назад)."""
    got = ahead(raw, ctx.clock.now().timestamp())
    if got is None:
        return ()
    fall = sess.skew - got
    if fall <= -NEWS_S:
        _put(ctx, sess, got)
        return ()
    if fall < NEWS_S:
        return ()
    if sess.asked is None:
        return ask(ctx, sess)
    if raw.get("t") != "snap":
        return ()                                         # отправлено до просьбы: сроком её ответа не судится
    spent = ctx.monotonic() - sess.asked
    sess.asked = None
    if fall > spent + 1:                                  # +1: `ts` — целые секунды
        _put(ctx, sess, got)
    return ()


def ask(ctx: Ctx, sess: Sess) -> Sequence[Out]:
    """Просьба о снимке, по которому судят о расхождении."""
    sess.asked = ctx.monotonic()
    return (("ask", {"what": "snap"}),)


def shown(ctx: Ctx, slot: int) -> int | None:
    """Последнее известное расхождение, с (больше нуля — часы шлюза впереди); меньше `SKEW_S` или не известно —
    `None`."""
    got = _stored(ctx, slot)
    return got if got is not None and abs(got) >= SKEW_S else None


def _stored(ctx: Ctx, slot: int) -> int | None:
    got = ctx.store.state.text("gwlink_skew", int(slot))
    try:
        return int(got) if got else None
    except ValueError:
        return None


def _put(ctx: Ctx, sess: Sess, value: int) -> None:
    """Записи о сессии уже нет (слот снят, устройство в нём сменилось) — писать не о ком. Отказ базы сессию не рвёт:
    память прежняя, и следующее слово повторит."""
    try:
        with ctx.store.tx(immediate=True):
            if ctx.store.state.text("gwlink_session", sess.slot) is None:
                return
            ctx.store.state.put("gwlink_skew", str(value), sess.slot)
    except Exception as e:                                # noqa: BLE001 — показ, а не работа канала
        log.warning("slots: расхождение часов слота %s не записано: %s", sess.slot, e)
        return
    sess.skew = value


__all__ = ["NEWS_S", "SKEW_S", "ahead", "ask", "heard", "opened", "shown"]
