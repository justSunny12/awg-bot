"""devices.py — слова отказов модуля устройств: новое устройство, имя, код передачи и его перевыпуск,
снятие, перенос в другой профиль.

Слова — те же, что говорил прежний слой, когда отказ модуля проходил через его обёртку
(добавление, переименование, передача другу, перевыдача приглашения, удаление, перепривязка): бот,
перешедший на агента, говорит человеку то же самое.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

NOT_FOUND: Final = "Устройство не найдено"
# устройство стоит в слоте шлюза: те же слова у передачи и у выдачи конфига (configs.py)
GATEWAY_LOCKED: Final = ("Это устройство — шлюз РФ-доступа: его нельзя "
                         "заблокировать, удалить, передать или выдать ему ссылку. "
                         "Сначала «🛑 Не шлюз?» в карточке устройства.")


def _via(data: Mapping[str, object]) -> str:
    """Что ответила служба хоста (или база) — хвостом слов, как у прежней обёртки (нет — «None», как там)."""
    return f"{data.get('via')}"


_Entry = Union[str, Callable[[Mapping[str, object]], str]]

# новое устройство: те же слова у устройства для передачи — оно заводится тем же путём
_ADD: Final[Mapping[str, _Entry]] = {
    "no_profile": "Пользователь не найден",
    "restart_pending": ("Бот ожидает перезапуска после завершения переезда — "
                        "перезапусти его в меню «🔧 Сервис» и повтори"),
    "no_seat": "Достигнут лимит устройств",
    "address_busy": lambda d: f"Конфликт при создании устройства, попробуй ещё раз: {_via(d)}",
    "core": lambda d: f"Не удалось применить конфиг на сервере: {_via(d)}",
}

WORDS: Final[Mapping[tuple[str, str], _Entry]] = {
    **{("devices.add", why): words for why, words in _ADD.items()},
    # предел устройства для передачи выше предела профиля — слова модуля трафика (traffic.py)
    **{("devices.add_handover", why): words for why, words in _ADD.items()},
    ("devices.rename", "no_device"): NOT_FOUND,
    ("devices.handover", "no_device"): NOT_FOUND,
    ("devices.handover", "gateway"): GATEWAY_LOCKED,
    ("devices.handover", "no_key"): ("Это устройство создавал не бот — передать его нельзя: "
                                     "у бота нет ссылки, которую можно было бы выдать другу"),
    ("devices.handover", "held"): "Устройством уже управляет друг",
    ("devices.handover_regenerate", "no_device"): NOT_FOUND,
    ("devices.handover_regenerate", "no_handover"): "Перевыдать код можно только для неактивированного приглашения",
    # снятие: устройства уже нет — не отказ (прежняя обёртка молча считала его снятым)
    ("devices.remove", "gateway"): GATEWAY_LOCKED,
    ("devices.remove", "core"): lambda d: f"Не удалось снять устройство на сервере: {_via(d)}",
    # перенос в другой профиль
    ("devices.move", "no_profile"): "Пользователь не найден",
    ("devices.move", "no_seat"): "У пользователя нет свободного слота — привязка отклонена",
    ("devices.move", "no_device"): NOT_FOUND,
    ("devices.move", "gateway"): GATEWAY_LOCKED,
    ("devices.move", "no_key"): "Это устройство создавал не бот — перевыпустить ключи нельзя",
    ("devices.move", "core"): lambda d: f"Не удалось перевыпустить ключи на сервере: {_via(d)}",
}

__all__ = ["GATEWAY_LOCKED", "NOT_FOUND", "WORDS"]
