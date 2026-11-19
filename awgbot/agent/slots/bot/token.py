"""token.py — токен бота шлюза на сервере: секрет `GW_BOT_TOKEN_<N>` в файле секретов агента, отметка «введён на
сервере» (`gw_token_push_N`), решение «без бота» (`gw_bot_off_N`), проверка, что бот годится слоту.

Токен бота шлюза меняют только на сервере (утёк — отозвали в BotFather, бот шлюза из мессенджера пропал), на шлюз
его везёт раздел `bot` документа — и только токен, введённый здесь: токен из секретов без отметки шлюзу не шлётся
(отметка — отпечаток токена `wire.gwchan.prints.section_print("token", …)`, тот же, что в 4.2.0). Бот может быть и
новым — шлюз продолжит со всей прежней настройкой под другим ботом; не годятся бот сервера AWG и бот, уже занятый
другим шлюзом (два агента на одном боте перехватывали бы обновления друг у друга). «Без бота» — тоже решение
администратора: токен уходит из секретов, отметка решения остаётся; новый токен её снимает.

Значение токена — секрет: не в событиях, не в отказах, не в журнале.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.agent.slots import _tails
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import BOT, BotBad, SLOTS_MAX
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.check import TOKEN_RE
from awgbot.proto.errors import ApiError

_FORM: Final = re.compile(TOKEN_RE + r"\Z")


def bad(why: BotBad) -> ApiError:
    return ApiError("failed", {"why": BOT, "bot": why})


def in_range(slot: int) -> bool:
    """Номер, у которого есть секрет токена (`BOT_TOKENS`)."""
    return 1 <= int(slot) <= SLOTS_MAX


def form_ok(token: str) -> bool:
    return _FORM.match(token) is not None


def head(token: str) -> str:
    """Номер бота из токена («123456789:…»)."""
    return token.split(":", 1)[0]


def get(ctx: Ctx, slot: int) -> str:
    """Токен слота из секретов; нет — пусто. Файл секретов не читается — `OSError` как есть."""
    if not in_range(slot):
        return ""
    return str(ctx.secrets.get(_tails.token_name(slot)) or "")


def put(ctx: Ctx, slot: int, token: str) -> None:
    """Записать токен слота. Не по форме файла — `failed{bot: form}`; не записан — `failed{bot: refused}`."""
    try:
        ctx.secrets.put(_tails.token_name(slot), token)
    except ValueError:
        raise bad("form") from None
    except OSError:
        raise bad("refused") from None


def drop(ctx: Ctx, slot: int) -> None:
    if in_range(slot):
        ctx.secrets.drop(_tails.token_name(slot))


def push_print(token: str) -> str:
    return prints.section_print("token", token.strip())


def mark(ctx: Ctx, slot: int, token: str) -> None:
    """Токен введён на сервере — едет шлюзу разделом `bot`; прежнее «без бота» этим снято."""
    ctx.store.state.put("gw_token_push", push_print(token), int(slot))
    ctx.store.state.drop("gw_bot_off", int(slot))


def pushed(ctx: Ctx, slot: int, token: str) -> bool:
    return bool(token) and ctx.store.state.text("gw_token_push", int(slot)) == push_print(token)


def off(ctx: Ctx, slot: int) -> bool:
    return ctx.store.state.text("gw_bot_off", int(slot)) == "1"


def off_put(ctx: Ctx, slot: int, on: bool) -> None:
    """Решение «без бота» (`on`) или его снятие. Решение «без бота» убирает и отметку «введён», и память о боте."""
    if not on:
        ctx.store.state.drop("gw_bot_off", int(slot))
        return
    ctx.store.state.drop("gw_token_push", int(slot))
    ctx.store.state.drop("gw_bot_me", int(slot))
    ctx.store.state.put("gw_bot_off", "1", int(slot))


def server_bot(ctx: Ctx) -> str:
    """Номер бота сервера AWG (адаптер Telegram); не называл себя — пусто."""
    number = int(ctx.telegram.adapter().number or 0)
    return str(number) if number > 0 else ""


__all__ = ["bad", "drop", "form_ok", "get", "head", "in_range", "mark", "off", "off_put", "push_print", "pushed",
           "put", "server_bot"]
