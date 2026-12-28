"""new.py — слова добавления устройства сверх общих (`creation`), слоями: пользователем — имя себе и другу, переключатель
«для кого», предел трафика другу; администратором профилю — имя и «добавить слот?». Место друга — из мест владельца: счёт с припиской, что слот его."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.devices.creation import NAME_HINT
from awgbot.render.profiles import terms as profile_terms
from awgbot.render.textfmt import rich
from awgbot.render.units import volume

FOR_FRIEND: Final = "👤 Это для друга"
FOR_ME: Final = "📱 Это для меня"
FRIEND_HINT: Final = "Как назвать? Пришли имя устройства сообщением — его увидит друг"


def name(used: int, limit: int, *, friend: bool) -> tuple[str, ...]:
    """«➕ Новое устройство · 1 из 3», другу — «👤 Устройство для друга · 1 из 3 · займёт твой слот»; предела мест нет —
    без счёта."""
    seats = f" · {used} из {limit}" if limit else ""
    if friend:
        return (rich.para(f"👤 <b>Устройство для друга</b>{seats}{' · займёт твой слот' if limit else ''}"),
                rich.para(FRIEND_HINT))
    return rich.para(f"➕ <b>Новое устройство</b>{seats}"), rich.para(NAME_HINT)


def friend_limit(called: str, profile_limit: int) -> str:
    """Предел ещё не заведённого устройства: «👤 «Телефон мамы» для друга — какой лимит трафика? Не больше 50 ГБ»."""
    cap = f" Не больше {volume(profile_limit)}" if profile_limit else ""
    return rich.para(f"👤 <b>«{escape(called)}» для друга</b> — какой лимит трафика?{cap}")


SLOT_ADD: Final = "➕ Слот и добавить"
# место заняли, пока администратор вводил имя
SEAT_TAKEN: Final = (f"Лимит устройств исчерпан, пока ты вводил имя: подними его словом «{profile_terms.LIMIT}» в строке "
                     "«Устройства» или удали лишнее")


def for_profile(used: int, limit: int, *, slot: bool) -> tuple[str, ...]:
    """Имя устройства профилю: «➕ Устройство профилю · 2 из 3»; `slot` — место добавится вместе с устройством."""
    seats = f" · {used} из {limit}" if limit else ""
    grows = (rich.para("Лимит вырастет на 1, когда устройство будет создано"),) if slot else ()
    return rich.para(f"➕ <b>Устройство профилю</b>{seats}"), rich.para(NAME_HINT), *grows


def full_profile(used: int, limit: int) -> str:
    """Мест у профиля нет — добавить слот?"""
    return rich.para(f"📱 <b>Лимит устройств исчерпан</b> · {used} из {limit}",
                     "Добавить слот? Лимит вырастет на 1, пользователь получит уведомление")


__all__ = ["FOR_FRIEND", "FOR_ME", "FRIEND_HINT", "SEAT_TAKEN", "SLOT_ADD", "for_profile", "friend_limit", "full_profile", "name"]
