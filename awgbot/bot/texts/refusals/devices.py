"""devices.py — слова отказов модуля устройств: новое устройство, имя, код передачи и его перевыпуск.

Слова — те же, что говорил прежний слой, когда отказ модуля проходил через его обёртку
(добавление, переименование, передача другу, перевыдача приглашения): бот, перешедший на агента,
говорит человеку то же самое.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

NOT_FOUND: Final = "Устройство не найдено"
# устройство стоит в слоте шлюза: те же слова у передачи и у выдачи конфига (configs.py)
GATEWAY_LOCKED: Final = ("Это устройство — шлюз РФ-доступа: его нельзя "
                         "заблокировать, удалить, передать или выдать ему ссылку. "
                         "Сначала «🛑 Не шлюз?» в карточке устройства.")

WORDS: Final[Mapping[tuple[str, str], Union[str, Callable[[Mapping[str, object]], str]]]] = {
    # новое устройство; мест нет (`no_seat`) — не слова, а строка «Лимит исчерпан…» экрана добавления
    ("devices.add", "no_profile"): "Пользователь не найден",
    ("devices.add", "restart_pending"): ("Бот ожидает перезапуска после завершения переезда — "
                                         "перезапусти его в меню «🔧 Сервис» и повтори"),
    ("devices.add", "address_busy"): lambda d: f"Конфликт при создании устройства, попробуй ещё раз: {d.get('via')}",
    ("devices.add", "core"): lambda d: f"Не удалось применить конфиг на сервере: {d.get('via')}",
    ("devices.rename", "no_device"): NOT_FOUND,
    ("devices.handover", "no_device"): NOT_FOUND,
    ("devices.handover", "gateway"): GATEWAY_LOCKED,
    ("devices.handover", "no_key"): ("Это устройство создавал не бот — передать его нельзя: "
                                     "у бота нет ссылки, которую можно было бы выдать другу"),
    ("devices.handover", "held"): "Устройством уже управляет друг",
    ("devices.handover_regenerate", "no_device"): NOT_FOUND,
    ("devices.handover_regenerate", "no_handover"): "Перевыдать код можно только для неактивированного приглашения",
}

__all__ = ["GATEWAY_LOCKED", "NOT_FOUND", "WORDS"]
