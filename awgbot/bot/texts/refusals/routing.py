"""routing.py — слова модуля доступа через шлюзы: отказы переключателей и причины, по которым адрес
не взят в личный список.

Переключатели. Прежний экран применял отметки молча: устройство, ставшее шлюзом, и устройство
владельца, у которого разрешение успели отозвать, просто не включались. Агент отказывает пачке
целиком (`gateway`, `not_allowed`) — человек слышит те же слова, что слышал прежде, когда доступ
профилю отзывали при открытом экране: «временно недоступен».

Причины отказа адреса (`DomainsAdded.refused[].why`) — те же фразы, что прежний слой брал у разбора
адреса: итог «➕ Сайт» печатает прежние байты.

Обвязка, списки и переключение — слова, которыми прежде говорили исключения: гостевой экземпляр
закрывал развёртывание и списки отказом с «На резерве это недоступно…» (развёртывание ставило их в
итог «РФ-доступ не развёрнут»), переключение — слова замка и поиска слота. Отказ скрипта обвязки при
переключении слов не имеет: прежде он уходил мимо обработчика, теперь — так же (внутренняя ошибка).
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.bot.texts.refusals.migration import GUEST
from awgbot.bot.texts.refusals.slots import GONE
from awgbot.bot.texts.routing.access import ROUTING_UNAVAILABLE

BUSY: Final = "Выполняется автоматическое переключение шлюза — повтори через несколько секунд"

WORDS: Final[Mapping[tuple[str, str], str]] = {
    ("routing.subject_put", "gateway"): ROUTING_UNAVAILABLE,
    ("routing.subject_put", "not_allowed"): ROUTING_UNAVAILABLE,
    ("routing.provision", "guest"): GUEST,
    ("routing.lists_refresh", "guest"): GUEST,
    ("routing.switch", "busy"): BUSY,
    ("routing.switch", "no_slot"): GONE,
}

# причина договора → слова итога «➕ Сайт»
REASONS: Final[Mapping[str, str]] = {
    "empty": "пусто",
    "idna": "не удалось разобрать имя",
    "ip": "это IP-адрес, а нужен домен",
    "too_long": "слишком длинное имя",
    "format": "нужен адрес вида sberbank.ru",
    "chars": "недопустимые символы в имени",
    "zone": "зона не может быть числом",
    "reserved": "этот домен добавлять нельзя",
    "duplicate": "уже в списке",
}


def reason(why: str) -> str:
    """Слова причины отказа адреса; причина, которой бот не знает, — её код как есть."""
    return REASONS.get(why, why)


__all__ = ["BUSY", "REASONS", "WORDS", "reason"]
