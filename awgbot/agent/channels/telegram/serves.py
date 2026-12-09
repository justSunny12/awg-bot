"""serves.py — исполнения портов: «бота нет» своего порта `Ui` и порт `notify.eventq.Dialog` очереди событий.

`NoUi` — место `Plug` порта, который исполняет бот: пока бот не подключён, каждый вызов — `unavailable`
(«бота нет»), модуль отвечает «не узнать» и исход не выдумывает. `Dialog` — нынешний адаптер для правила
«диалог открыт»: `telegram:<номер бота>`; адаптера нет или бот себя ещё не назвал — `None`.
"""
from __future__ import annotations

from typing import Final, NoReturn

from awgbot.agent.channels.telegram.api import Api
from awgbot.agent.channels.telegram.model import AdapterInfo, BotIdentity, UiLoaded
from awgbot.agent.identity.model import Adapter as Seen
from awgbot.proto.errors import ApiError
from awgbot.proto.types import BotToken, Fd

BOT: Final = "bot"


def _absent() -> NoReturn:
    raise ApiError("unavailable", {"via": BOT})


class NoUi:
    """`Ui` без бота."""

    def identity(self) -> AdapterInfo:
        _absent()

    def getme(self, token: BotToken) -> BotIdentity | None:
        _absent()

    def ui_export(self) -> Fd:
        _absent()

    def ui_import(self, part: Fd) -> UiLoaded:
        _absent()


class Dialog:
    """`notify.eventq.Dialog` над договором канала."""

    def __init__(self, api: Api) -> None:
        self._api: Final = api

    def adapter(self) -> Seen | None:
        got = self._api.adapter()
        if not got.on or not got.number:
            return None
        return f"telegram:{got.number}"


__all__ = ["Dialog", "NoUi"]
