"""join.py — сессия сопряжения заявки слота: от первого слова шлюза до конца, слова — части сопряжения (`Pairing`).

Сессия сопряжения живёт отдельно от обычной сессии слота: ни `role`, ни документа, ни доставок. Шлюз её
подписывает ключом из закрытого ключа токена (`Pairing.key`); первое слово — `hello` линии сервера с полями
сопряжения (`join`, `eph`), его и адрес шлюза получает `Pairing.opened`, её ответ (`join_eph` — с нонсом сервера,
либо отказ `join_refused`) уходит первым. Дальше часть сопряжения получает только слова фазы сопряжения по словарю
(`link_ack`); итог перехода ключей `link_done` — без ответа; любое другое слово или слово не по форме — разрыв.
Отказ `join_refused` — последнее слово сессии. Живая сессия сопряжения на слот одна: новая вытесняет прежнюю.

Шлюз другой линии в сессии сопряжения получает одно слово `need_release` и закрытую сессию, шлюз чужой формы —
молчание; заявке — вариант `refused_release` события хода (`Pairing.refused`), заявка ждёт до срока; слот в
состояние «чужая линия» не переходит и поставщику чужой формы такая сессия не отдаётся (`server.py`).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Pairing
from awgbot.agent.slots.channel.inbound import emit
from awgbot.agent.slots.channel.registry import Registry
from awgbot.agent.slots.channel.session import Ended, Sess
from awgbot.agent.slots.channel.transport import TooLong
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.proto.types import Addr4

log = logging.getLogger("awgbot.agent.slots")

# слова шлюза фазы сопряжения по словарю (кроме первого — оно уже принято)
_JOIN_WORDS: Final = frozenset(k for k, w in kinds.WORDS.items() if w.side == "gateway" and "join" in w.phase
                               and "first" not in w.phase)


def run(ctx: Ctx, reg: Registry, sess: Sess, hello: Message, pairing: Pairing) -> None:
    slot = SlotId(sess.slot)
    old = reg.put(sess)
    if old is not None:
        old.close()
    try:
        if not (emit(ctx, sess, pairing.opened(slot, hello, Addr4(sess.conn.peer))) and sess.alive):
            return
        _loop(ctx, sess, pairing)
    except Exception as e:                                # noqa: BLE001 — сбой части — отказ сессии, не слушателя
        log.warning("slots: сессия сопряжения слота %s закрыта сбоем: %s", slot, e)
    finally:
        sess.close()
        if reg.off(sess):
            try:
                pairing.closed(slot)
            except Exception as e:                        # noqa: BLE001
                log.warning("slots: часть сопряжения на закрытии сессии слота %s: %s", slot, e)


def _loop(ctx: Ctx, sess: Sess, pairing: Pairing) -> None:
    slot = SlotId(sess.slot)
    while sess.alive:
        try:
            raw = sess.recv(None)
        except Ended:
            return
        except (TooLong, envelope.EnvelopeError) as e:
            log.warning("slots: сессия сопряжения слота %s — строка не принята: %s", slot,
                        e.code if isinstance(e, envelope.EnvelopeError) else "too_long")
            return
        if raw is None:
            continue
        kind = raw.get("t")
        if kind == "link_done":
            continue                                      # итог перехода ключей — для журнала шлюза
        if kind not in _JOIN_WORDS:
            log.warning("slots: сессия сопряжения слота %s прислала %r — разрыв", slot, str(kind)[:32])
            return
        try:
            msg = kinds.parse("gateway", raw)
        except kinds.WordError as e:
            log.warning("slots: сессия сопряжения слота %s — слово %r не по форме (%s) — разрыв", slot,
                        str(kind)[:32], e.field or e.why)
            return
        if not (emit(ctx, sess, pairing.word(slot, msg)) and sess.alive):
            return


__all__ = ["run"]
