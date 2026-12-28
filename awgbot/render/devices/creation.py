"""creation.py — слова заведения устройства, общие у ролей и у гайда: подсказка к имени, «создано», мест нет и отказы.

Мест нет — сразу с тем, что делать: сколько удалить. Имена экранируются здесь."""
from __future__ import annotations

import html
from typing import Final

from awgbot.render.units import volume

NAME_HINT: Final = "Как назвать? Пришли имя устройства сообщением, например: «iPhone»"

# отказы заведения; слово — без значка: его ставит тот, кто показывает (всплывашка или строка итога)
POOL_FULL: Final = "Свободных адресов на сервере не осталось — устройство не создано"
ADDRESS_BUSY: Final = "Адрес только что заняло другое устройство — попробуй ещё раз"
NO_SEAT: Final = "Лимит устройств исчерпан"            # сколько удалить, не узнать


def created(name: str, profile_limit: int = 0) -> str:
    """«✅ Устройство «iPhone» создано · трафик в пределах 100 ГБ профиля»; у профиля предела нет — без хвоста."""
    within = f" · трафик в пределах {volume(profile_limit)} профиля" if profile_limit else ""
    return f"✅ Устройство «{html.escape(name)}» создано{within}"


def full(used: int, limit: int) -> str:
    """Мест нет: сколько удалить, чтобы встало одно новое."""
    return f"Лимит исчерпан: чтобы добавить новое, удали {used - limit + 1}"


def over(profile_limit: int) -> str:
    """Предел устройства выше предела профиля."""
    return f"Не больше {volume(profile_limit)} — лимита профиля"


__all__ = ["ADDRESS_BUSY", "NAME_HINT", "NO_SEAT", "POOL_FULL", "created", "full", "over"]
