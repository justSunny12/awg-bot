"""delete.py — слова удаления профиля у администратора: вопрос слоем с последствиями, всплывашка удаления и отказ, когда
AWG снял не всё. Имена экранируются здесь; во всплывашках разметки нет."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render import person
from awgbot.render.person import Person
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.units import plural_ru

DELETE_DO: Final = "🗑 Удалить"
ADMIN_UNDELETABLE: Final = "Профиль администратора нельзя удалить"
LENT_MAX: Final = 5                     # строк о переданных; больше — на одну меньше и счёт остальных


def _with(n: int) -> str:
    return f"{n} {plural_ru(n, 'устройством', 'устройствами', 'устройствами')}"


def ask(name: str, n_devices: int, lent: Sequence[tuple[Person, str]]) -> str:
    """«🗑 Удалить профиль Ксюша?»: чьи ссылки перестанут работать и кто потеряет переданное ((держатель, устройство))."""
    lines = [f"🗑 <b>Удалить профиль {_e(name)}?</b>"]
    if n_devices:
        them = "его ссылка перестанет" if n_devices == 1 else "их ссылки перестанут"
        lines.append(f"Вместе с {_with(n_devices)} — {them} работать" + (";" if lent else ""))
    shown = lent if len(lent) <= LENT_MAX else lent[:LENT_MAX - 1]
    lines += [f"профиль {person.link(holder)} потеряет доступ к переданному устройству «{_e(device)}»"
              for holder, device in shown]
    if len(shown) < len(lent):
        lines.append(f"и ещё {len(lent) - len(shown)}")
    return rich.para(*lines)


def deleted_toast(name: str, n_devices: int) -> str:
    return f"Профиль {name} удалён" + (f" вместе с {_with(n_devices)}" if n_devices else "")


def kept(name: str, devices: Sequence[str]) -> str:
    """Профиль не удалён: AWG не снял часть устройств — удали его, и доступ по ним остался бы. Устройства пропали после
    удаления — имён нет, и назвать нечего."""
    if len(devices) == 1:
        what = f"устройство «{devices[0]}», доступ по нему остался бы"
    else:
        n = len(devices)
        what = (f"{n} {plural_ru(n, 'устройство', 'устройства', 'устройств')}" if n else "часть устройств") + ", доступ по ним остался бы"
    return f"Профиль {name} не удалён: AWG не снял {what}. Проверь AWG в «🔧 Сервис» и повтори"


__all__ = ["ADMIN_UNDELETABLE", "DELETE_DO", "LENT_MAX", "ask", "deleted_toast", "kept"]
