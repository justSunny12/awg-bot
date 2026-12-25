"""new.py — слова добавления устройства пользователем сверх общих (`creation`), слоями: имя себе и другу, переключатель
«для кого», предел трафика другу. Место друга — из мест владельца: счёт с припиской, что слот его."""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.devices.creation import NAME_HINT
from awgbot.render.textfmt import rich
from awgbot.render.units import volume

FOR_FRIEND: Final = "👤 Это для друга"
FOR_ME: Final = "📱 Это для меня"
FRIEND_HINT: Final = "Как назвать? Имя увидит друг"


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
# место заняли, пока администратор вводил имя: «✏️ Изменить» — кнопка карточки профиля
SEAT_TAKEN: Final = "Достигнут лимит устройств, пока ты вводил имя: подними лимит в «✏️ Изменить» или удали лишнее"


def profile_prompt(name: str, used: int, limit: int) -> str:
    """«➕ Устройство профилю Ксюша · 2 из 3» и вопрос имени; предела мест нет — без счёта."""
    seats = f" · {used} из {limit}" if limit else ""
    return f"➕ <b>Устройство профилю {escape(name)}</b>{seats}\nКак назвать?"


def created_for(name: str, who: str) -> str:
    """Итог заведения профилю; `who` — ссылка на профиль."""
    return f"✅ Устройство «{escape(name)}» создано для профиля {who}"


__all__ = ["FOR_FRIEND", "FOR_ME", "FRIEND_HINT", "SEAT_TAKEN", "SLOT_ADD", "created_for", "friend_limit", "name",
           "profile_prompt"]
