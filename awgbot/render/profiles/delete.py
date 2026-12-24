"""delete.py — слова удаления профиля у администратора: подтверждение с последствиями, всплывашка удаления, частичное
удаление; подписи кнопок.

Перечни держателей переданного и оставшихся устройств предела числом не имеют: показываются все, сколько влезает
в сообщение (`TEXT_MAX` видимых знаков в единицах UTF-16, как считает Telegram: эмодзи — две), остальное —
«и ещё N». Иначе у профиля с сотнями устройств экран не дошёл бы вовсе.
"""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.render.events import plain
from awgbot.render.textfmt import TEXT_MAX, _u16
from awgbot.render.textfmt.base import _e, tg_link
from awgbot.render.units import plural_ru

DELETE_DO: Final = "🗑 Удалить"
RETRY: Final = "🔁 Повторить"
ADMIN_UNDELETABLE: Final = "Профиль администратора нельзя удалить"
DELETE_PARTIAL_TOAST: Final = "AWG не ответил — профиль не удалён"

# переданное устройство: (имя держателя, номер его аккаунта Telegram — 0, если нет, короткое имя, имя устройства)
Lent = tuple[str, int, str, str]


def _more(n: int) -> str:
    return f"и ещё {n}"


def _size(lines: Sequence[str]) -> int:
    return _width("\n".join(lines))


def _width(marked: str) -> int:
    return _u16(plain(marked))


def delete_ask(name: str, n_devices: int, lent: Sequence[Lent], *, limit: int = TEXT_MAX) -> str:
    """«🗑 Удалить профиль Ксюша?» и последствия: ссылки устройств и держатели переданных."""
    lines = [f"🗑 Удалить профиль {_e(name)}?"]
    if n_devices:
        word = plural_ru(n_devices, "устройством", "устройствами", "устройствами")
        them = "его ссылка перестанет" if n_devices == 1 else "их ссылки перестанут"
        lines.append(f"Вместе с {n_devices} {word} — {them} работать" + (";" if lent else ""))
    for i, (holder, tg_id, handle, device) in enumerate(lent):
        line = f"профиль {tg_link(holder, tg_id, handle)} потеряет доступ к переданному устройству «{_e(device)}»"
        rest = len(lent) - i - 1
        if _size(lines + [line] + ([_more(rest)] if rest else [])) <= limit:
            lines.append(line)
            continue
        lines.append(_more(len(lent) - i))
        break
    return "\n".join(lines)


def deleted_toast(name: str, n_devices: int) -> str:
    """Всплывашка удаления профиля — простой текст: в ней разметка не разбирается."""
    if not n_devices:
        return f"Профиль {name} удалён"
    word = plural_ru(n_devices, "устройством", "устройствами", "устройствами")
    return f"Профиль {name} удалён вместе с {n_devices} {word}"


def delete_partial(name: str, kept: Sequence[str], *, limit: int = TEXT_MAX) -> str:
    """Профиль не удалён: AWG не снял часть устройств — без этого доступ по ним остался бы."""
    word = "устройство" if len(kept) == 1 else "устройства"
    them = "нему" if len(kept) == 1 else "ним"

    head = f"⚠️ Профиль {_e(name)} не удалён: AWG не снял {word} "
    tail = (f" — без этого доступ по {them} остался бы. Проверь, отвечает ли AWG («🔁 Перезапуск AWG» в «🔧 Сервис»), "
            "и повтори")
    shown = [f"«{_e(x)}»" for x in kept]
    k = _fit(_width(head + tail), [_width(x) for x in shown], limit)
    names = ", ".join(shown[:k])
    rest = len(kept) - k
    if rest:
        names = f"{names} {_more(rest)}" if names else _more(rest)
    if not names:                       # имён не узнать (устройства пропали после удаления) — без пустого места
        return head.rstrip() + tail
    return head + names + tail


def _fit(fixed: int, widths: Sequence[int], limit: int) -> int:
    """Сколько имён показать: все, если влезают; иначе — больше всех, при котором влезает и хвост «и ещё N».
    Длина копится по именам, текст целиком не пересобирается: при тысячах устройств пересборка на каждом шаге
    стоила бы секунды, а обработчик держит цикл бота. Разметка имён — только экранирование, тегов в ней нет,
    поэтому видимая длина текста — сумма видимых длин частей. С хвостом длина растёт с каждым именем (имя с
    разделителем длиннее, чем укорачивается число в хвосте), поэтому первое переполнение кончает подбор; весь
    перечень без хвоста бывает короче перечня без последнего имени с хвостом — его проверка отдельная."""
    if fixed + sum(widths) + 2 * max(len(widths) - 1, 0) <= limit:
        return len(widths)
    used, best = 0, 0
    for k in range(len(widths)):
        if fixed + used + (1 if k else 0) + _u16(_more(len(widths) - k)) > limit:
            break
        best = k
        used += widths[k] + (2 if k else 0)
    return best


__all__ = ["ADMIN_UNDELETABLE", "DELETE_DO", "DELETE_PARTIAL_TOAST", "Lent", "RETRY", "delete_ask", "delete_partial",
           "deleted_toast"]
