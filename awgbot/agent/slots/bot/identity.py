"""identity.py — кто бот шлюза: по ответу мессенджера на токен (`me`, его приносит вызывающий) и по перечню адаптеров
снимка шлюза.

Память ответа — `gw_bot_me_N = {token_id, handle, name}`; она верна, пока токен тот же (`token_id` — отпечаток
нынешнего токена слота): токен сменился — ответ о прежнем боте не годится. Нет годной памяти — бот из адаптеров
последнего снимка (шлюз знает своего бота сам). Модуль сам в мессенджер не ходит: имя бота без ответа на токен
придёт со снимком шлюза.
"""
from __future__ import annotations

import hashlib

from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.bot import token as tok
from awgbot.agent.slots.model import BotIdent


def token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:12] if token else ""


def remember(ctx: Ctx, slot: int, token: str, me: BotIdentity) -> None:
    ctx.store.state.put_json("gw_bot_me", {"token_id": token_id(token), "handle": str(me.username)[:32],
                                           "name": str(me.name)[:64]}, int(slot))


def cached(ctx: Ctx, slot: int, token: str) -> BotIdent | None:
    got = ctx.store.state.obj("gw_bot_me", int(slot))
    handle = str(got.get("handle") or "")
    if not handle or not token or got.get("token_id") != token_id(token):
        return None
    return BotIdent(provider="telegram", handle=handle[:32], name=str(got.get("name") or "")[:64])


def of_snapshot(ctx: Ctx, slot: int) -> BotIdent | None:
    snap = ctx.store.state.snap(int(slot))
    if snap is None or not snap.adapters:
        return None
    a = next((x for x in snap.adapters if x.p == "telegram" and x.handle), None)
    return None if a is None else BotIdent(provider="telegram", handle=a.handle[:32], name=a.name[:64])


def of_token(ctx: Ctx, slot: int, token: str) -> BotIdent | None:
    """Кто бот шлюза слота при уже прочитанном токене слота (`token` — нынешний секрет, пусто — нет); не известно —
    `None`."""
    return cached(ctx, slot, token) or of_snapshot(ctx, slot)


def identity(ctx: Ctx, slot: int) -> BotIdent | None:
    """Кто бот шлюза слота; не известно — `None`."""
    return of_token(ctx, slot, tok.get(ctx, slot))


__all__ = ["cached", "identity", "of_snapshot", "of_token", "remember", "token_id"]
