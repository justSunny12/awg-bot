"""serves.py — исполнения портов: «соседа нет» своих портов (их объявляет владелец порта) и порт
`notify.eventq.Dialog` очереди событий.

`NoExec`, `NoUi` — места `Plug` портов, которые исполняет бот: пока бот не подключён, каждый вызов —
`unavailable` («бота нет»), модуль отвечает «не узнать» и исход не выдумывает. `NoPair` — роль без
пары: пары нет, обслуживать некого, сказать некому. `Dialog` — нынешний адаптер для правила «диалог
открыт»: `telegram:<номер бота>`; адаптера нет или бот себя ещё не назвал — `None`.
"""
from __future__ import annotations

from typing import Final, NoReturn

from awgbot.agent.channels.telegram.api import Api
from awgbot.agent.channels.telegram.model import (AdapterInfo, BotIdentity, HookInfo, PollWhy, PollWord, Token,
                                                  UiLoaded, UiScope)
from awgbot.agent.identity.model import Adapter as Seen
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Fd, Port

BOT: Final = "bot"


def _absent() -> NoReturn:
    raise ApiError("unavailable", {"via": BOT})


class NoExec:
    """`TgExec` без бота."""

    def webhook_info(self) -> HookInfo | None:
        _absent()

    def delete_webhook(self) -> bool:
        _absent()

    def set_webhook(self, port: Port, cert: str) -> bool:
        _absent()

    def poll_start(self) -> bool:
        _absent()

    def poll_stop(self) -> bool:
        _absent()

    def release(self) -> bool:
        _absent()


class NoUi:
    """`Ui` без бота."""

    def identity(self) -> AdapterInfo:
        _absent()

    def getme(self, token: Token) -> BotIdentity | None:
        _absent()

    def ui_export(self, scope: UiScope) -> Fd:
        _absent()

    def ui_import(self, part: Fd, scope: UiScope) -> UiLoaded:
        _absent()


class NoPair:
    """`Pair` роли без пары."""

    def paired(self) -> bool:
        return False

    def serving(self) -> bool:
        return False

    def guest_allow(self) -> None:
        return None

    def poll_said(self, word: PollWord, why: PollWhy, url: str) -> None:
        return None

    def took(self) -> None:
        return None


class Dialog:
    """`notify.eventq.Dialog` над договором канала."""

    def __init__(self, api: Api) -> None:
        self._api: Final = api

    def adapter(self) -> Seen | None:
        got = self._api.adapter()
        if not got.on or not got.number:
            return None
        return f"telegram:{got.number}"


__all__ = ["Dialog", "NoExec", "NoPair", "NoUi"]
