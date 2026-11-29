"""ops.py — исполнение договора модуля channels.telegram.

Тела — по смыслу: адаптер установки (`_adapter`), часть интерфейса, ждущая бота (`_ui`). Здесь — договор
целиком.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.channels.telegram._adapter import Adapters
from awgbot.agent.channels.telegram._ui import Parts
from awgbot.agent.channels.telegram.model import Adapter, BotIdentity, Print, Token, UiLoaded, UiPart
from awgbot.proto.types import Fd


class Telegram:
    def __init__(self, *, adapters: Adapters, parts: Parts) -> None:
        self._adapters: Final = adapters
        self._parts: Final = parts

    # ── адаптер ──────────────────────────────────────────────────────────────

    def adapter_up(self) -> None:
        self._adapters.adapter_up()

    def adapter(self) -> Adapter:
        return self._adapters.adapter()

    def probe(self, token: Token) -> BotIdentity:
        return self._adapters.probe(token)

    def adapter_put(self, token: Token) -> Adapter:
        return self._adapters.adapter_put(token)

    def adapter_lay(self, token: Token) -> Adapter:
        return self._adapters.adapter_lay(token)

    def adapter_on(self) -> Adapter:
        return self._adapters.adapter_on()

    def adapter_off(self) -> bool:
        return self._adapters.adapter_off()

    # ── часть интерфейса ─────────────────────────────────────────────────────

    def ui_pending(self) -> UiPart | None:
        return self._parts.pending()

    def ui_take(self, print: Print) -> Fd:
        return self._parts.take(print)

    def ui_taken(self, print: Print, loaded: UiLoaded) -> None:
        self._parts.taken(print, loaded)

    def ui_put(self, part: Fd) -> UiPart:
        return self._parts.put(part)

    def ui_export(self) -> Fd:
        return self._parts.export(self._adapters.adapter().on)


__all__ = ["Telegram"]
