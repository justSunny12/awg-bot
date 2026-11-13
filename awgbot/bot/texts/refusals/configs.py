"""configs.py — слова отказов модуля конфигов: конфиг устройства человеку.

Те же, что говорил прежний слой, выдавая ссылку, QR или файл: устройства нет, оно в слоте
шлюза, ключа у сервера нет (добавлено не ботом), гостевой экземпляр покажет конфиг после
возврата пользователей.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.bot.texts.refusals.devices import GATEWAY_LOCKED, NOT_FOUND

LATER: Final = ("📄 Конфигурацию этого устройства покажу, когда сервер вернётся в строй. VPN на нём "
                "работает, как прежде")

WORDS: Final[Mapping[tuple[str, str], str]] = {
    ("configs.of_device", "no_device"): NOT_FOUND,
    ("configs.of_device", "gateway"): GATEWAY_LOCKED,
    ("configs.of_device", "later"): LATER,
    ("configs.of_device", "no_key"): ("Это устройство создавал не бот — приватного ключа у него нет, "
                                      "выдать ссылку не из чего. Удали его и добавь новое через бота."),
}

__all__ = ["LATER", "WORDS"]
