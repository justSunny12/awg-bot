"""_token.py — чей токен у Telegram и помощники адаптера без его состояния.

Проверка токена — одна у пробы (`probe`) и у смены с ожиданием (`adapter_put`): форма `bot_token`, затем бот
установки показывает токен Telegram (`Ui.getme`). Telegram токен не принял — отказ `failed{token}` с той же
проверкой, что назвал бот (`shape` — форма, иначе `refused`); бота нет или Telegram не ответил — «не узнать»
(`None`): пробе это отказ `no_adapter`, смене — итог скажет бот на новом токене.
"""
from __future__ import annotations

from awgbot.agent.channels.telegram.api import Ui
from awgbot.agent.channels.telegram.model import NO_ADAPTER, TOKEN, AdapterInfo, BotIdentity, Heard, TokenCheck
from awgbot.agent.kernel.wiring import Plug
from awgbot.proto.errors import ApiError
from awgbot.proto.types import bot_token


def token_refused(check: TokenCheck) -> ApiError:
    return ApiError("failed", {"why": TOKEN, "check": check})


def no_adapter() -> ApiError:
    return ApiError("failed", {"why": NO_ADAPTER})


def shown(ui: Plug[Ui], token: str) -> BotIdentity | None:
    """Токен не по форме или Telegram его не принял — отказ; бот назвал владельца токена — он; бота нет или
    Telegram не ответил — `None`."""
    if not bot_token(token):
        raise token_refused("shape")
    try:
        return ui.get().getme(token)
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == TOKEN:
            raise token_refused("shape" if e.data.get("check") == "shape" else "refused") from None
        return None


def heard_of(info: AdapterInfo) -> Heard:
    """Слово бота о Telegram по ответу «кто ты»: `ok` ложь без причины — Telegram не ответил (как в `AdapterInfo`)."""
    if info.ok:
        return "ok"
    return "refused" if info.why == "refused" else "unreachable"


def bot_of(token: str) -> int:
    """Номер бота токена — его часть до двоеточия (форма уже проверена)."""
    return as_int(token.partition(":")[0])


def as_int(value: object) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


__all__ = ["as_int", "bot_of", "heard_of", "no_adapter", "shown", "token_refused"]
