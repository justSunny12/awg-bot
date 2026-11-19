"""foreign.py — соединение стороны чужой формы, отданное поставщику `ForeignHello` (исполнение `api.ForeignSession`).

Поставщика нет (порт не поставлен) — каждое приветствие чужой формы закрывается молча, в сокет не пишется ни
байта. Поставщик есть и у приветствия годный нонс — слоты сначала записывают состояние «чужая линия», затем зовут
`take`: `True` — соединение у поставщика (слоты из сокета больше не читают, а держат его в реестре сессий слота:
закроют при остановке, снятии слота и новой сессии того же слота); `False`, отказ или сбой поставщика — закрыто
молча. Тела слоты не разбирают и словарём не проверяют: подпись — ключом канала слота нонсом шлюза, первое слово
сервера несёт нонс сервера полем `nonce`, номер `seq` — у слотов в обе стороны.
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel.session import Ended, Sess
from awgbot.agent.slots.channel.transport import TooLong
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")


class Foreign:
    """`api.ForeignSession` над сессией слота вида `foreign`."""

    def __init__(self, ctx: Ctx, sess: Sess, opened_at: Moment, gone: Callable[[Sess], None]) -> None:
        self.opened_at = opened_at
        self._ctx: Final = ctx
        self._sess: Final = sess
        self._gone: Final = gone

    def send(self, kind: str, body: Json) -> bool:
        if not isinstance(body, dict):
            raise ValueError("body")
        if not self._sess.alive:
            return False
        ok = self._sess.send_raw(kind, body, self._ctx.clock.now().timestamp())
        if not ok:
            self._gone(self._sess)
        return ok

    def recv(self, timeout_s: float) -> Json | None:
        if not self._sess.alive:
            return None
        try:
            raw = self._sess.recv(max(0.0, float(timeout_s)))
        except (Ended, TooLong, envelope.EnvelopeError) as e:
            if not isinstance(e, Ended):
                log.info("slots: соединение чужой формы слота %s закрыто: %s", self._sess.slot, e)
            self.close()
            return None
        if raw is None:
            return None
        out: Json = dict(raw)
        return out

    def close(self) -> None:
        self._sess.close()
        self._gone(self._sess)


def offer(ctx: Ctx, sess: Sess, hello: dict[str, Json], keep: Callable[[Sess], bool],
          gone: Callable[[Sess], None]) -> bool:
    """Отдать соединение поставщику, если он есть и у приветствия годный нонс. `keep` — поставить сессию в
    реестр слота (вытесняет прежнюю); `False` — слот уже снят. `True` — соединение у поставщика."""
    if not ctx.foreign_hello.bound:
        return False
    try:
        sess.cn = envelope.nonce_from(hello.get("nonce"))
    except envelope.EnvelopeError:
        return False
    if not keep(sess):
        return False
    session = Foreign(ctx, sess, ctx.clock.moment(), gone)
    try:
        taken = bool(ctx.foreign_hello.get().take(SlotId(sess.slot), dict(hello), session))
    except Exception as e:                                # noqa: BLE001 — отказ или сбой поставщика: закрыть молча
        log.warning("slots: поставщик приветствий чужой формы не взял соединение слота %s: %s", sess.slot, e)
        taken = False
    if not taken:
        session.close()
    return taken


__all__ = ["Foreign", "offer"]
