"""creation.py — слова заведения устройства, общие у ролей и у гайда: приглашение к имени, «создано», мест нет и отказы.

Мест нет — сразу с тем, что делать: сколько удалить. Имена экранируются здесь."""
from __future__ import annotations

import html
from typing import Final

from awgbot.render.screen import head
from awgbot.render.units import volume

NAME_HINT: Final = "Как назвать? Например: «iPhone»"

# отказы заведения; слово — без значка: его ставит тот, кто показывает (всплывашка или строка итога)
POOL_FULL: Final = "Свободных адресов на сервере не осталось — устройство не создано"
ADDRESS_BUSY: Final = "Адрес только что заняло другое устройство — попробуй ещё раз"
NO_SEAT: Final = "Лимит устройств исчерпан"            # сколько удалить, не узнать


def prompt(used: int, limit: int) -> str:
    """«➕ Новое устройство · 1 из 3» и приглашение к имени; предела мест нет — без счёта."""
    return f"{head('➕ Новое устройство', meta=[f'{used} из {limit}' if limit else ''])}\n\n{NAME_HINT}"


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


__all__ = ["ADDRESS_BUSY", "NAME_HINT", "NO_SEAT", "POOL_FULL", "created", "full", "over", "prompt"]
