"""token.py — токен бота шлюза на сервере: секрет `GW_BOT_TOKEN_<N>` в файле секретов агента, отметка «введён на
сервере» (`gw_token_push_N`), проверка, что бот годится слоту.

Токен бота шлюза меняют только на сервере (утёк — отозвали в BotFather, бот шлюза из мессенджера пропал), на шлюз
его везёт раздел `bot` документа — и только токен, введённый здесь: токен из секретов без отметки шлюзу не шлётся
(отметка — отпечаток токена `wire.gwchan.prints.section_print("token", …)`, тот же, что в 4.2.0). Бот может быть и
новым — шлюз продолжит со всей прежней настройкой под другим ботом; не годятся бот сервера AWG и бот, уже занятый
другим шлюзом (два агента на одном боте перехватывали бы обновления друг у друга).

Токен, введённый к заявке сопряжения (`join_bot_put`), лежит вторым именем — `GW_JOIN_BOT_TOKEN_<N>` — и секретом
слота становится только после верного кода (`part.carry`): отмена или срок заявки оставляют слоту прежний токен,
прежнюю отметку и память о боте.

Значение токена — секрет: не в событиях, не в отказах, не в журнале.
"""
from __future__ import annotations

import re
from typing import Final, Mapping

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


Tokens = Mapping[str, str]                            # записи файла секретов модуля одним чтением (`load`)


def load(ctx: Ctx) -> dict[str, str]:
    """Все токены одним чтением файла: проход, сверяющий несколько номеров, видит одно состояние файла и не читает
    его на каждое имя. Файл не читается (или не в UTF-8) — `OSError`/`ValueError` как есть."""
    return dict(ctx.secrets.items())


def loaded(ctx: Ctx) -> dict[str, str]:
    """`load` для действий и чтений договора: отказ файла — `failed{bot: refused}`, а не сырое исключение."""
    try:
        return load(ctx)
    except (OSError, ValueError):
        raise bad("refused") from None


def of(tokens: Tokens, slot: int) -> str:
    """Токен слота из прочитанного (`load`); нет — пусто."""
    return str(tokens.get(_tails.token_name(slot)) or "") if in_range(slot) else ""


def join_of(tokens: Tokens, slot: int) -> str:
    """Токен заявки номера из прочитанного (`load`); нет — пусто."""
    return str(tokens.get(_tails.join_token_name(slot)) or "") if in_range(slot) else ""


def get(ctx: Ctx, slot: int) -> str:
    """Токен слота из секретов; нет — пусто. Файл секретов не читается — `OSError` как есть."""
    if not in_range(slot):
        return ""
    return str(ctx.secrets.get(_tails.token_name(slot)) or "")


def join_get(ctx: Ctx, slot: int) -> str:
    """Токен заявки номера из секретов; нет — пусто. Файл секретов не читается — `OSError` как есть."""
    if not in_range(slot):
        return ""
    return str(ctx.secrets.get(_tails.join_token_name(slot)) or "")


def read(ctx: Ctx, slot: int, *, join: bool = False) -> str:
    """То же, что `get`/`join_get`, для действий: файл секретов не читается (или не в UTF-8 —
    `UnicodeDecodeError`) — `failed{bot: refused}`, а не сырое исключение мимо договора."""
    try:
        return join_get(ctx, slot) if join else get(ctx, slot)
    except (OSError, ValueError):
        raise bad("refused") from None


def put(ctx: Ctx, slot: int, token: str, *, join: bool = False) -> None:
    """Записать токен слота (`join` — заявки номера). Не по форме файла — `failed{bot: form}`; не записан —
    `failed{bot: refused}`."""
    try:
        ctx.secrets.put(_tails.join_token_name(slot) if join else _tails.token_name(slot), token)
    except ValueError:
        raise bad("form") from None
    except OSError:
        raise bad("refused") from None


def join_drop(ctx: Ctx, slot: int) -> None:
    """Убрать токен заявки номера. Файл не записан — `OSError` как есть."""
    ctx.secrets.drop(_tails.join_token_name(slot))


def push_print(token: str) -> str:
    return prints.section_print("token", token.strip())


def mark(ctx: Ctx, slot: int, token: str) -> None:
    """Токен введён на сервере — едет шлюзу разделом `bot`."""
    ctx.store.state.put("gw_token_push", push_print(token), int(slot))


def pushed(ctx: Ctx, slot: int, token: str) -> bool:
    return bool(token) and ctx.store.state.text("gw_token_push", int(slot)) == push_print(token)


def server_bot(ctx: Ctx) -> str:
    """Номер бота сервера AWG (адаптер Telegram); не называл себя — пусто."""
    number = int(ctx.telegram.adapter().number or 0)
    return str(number) if number > 0 else ""


__all__ = ["Tokens", "bad", "form_ok", "get", "head", "in_range", "join_drop", "join_get", "join_of", "load", "loaded",
           "mark", "of", "push_print", "pushed", "put", "read", "server_bot"]
