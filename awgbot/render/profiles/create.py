"""create.py — слова нового профиля (имя → устройства → трафик → срок), приглашения и удаления профиля; подписи кнопок
приглашения (их же берёт приглашение другу) и удаления.

Строки — из простых значений: имя, предел мест (0 — без предела), предел трафика (ГБ на шагах мастера, байты на
экране приглашения; 0 — без предела), конец подписки как показан (`None` — бессрочная), имена устройств и
держателей. Год в дате — только не текущий (часы показа).
"""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e, _n_devices, tg_link
from awgbot.render.units import plural_ru, volume

# ── мастер нового профиля ────────────────────────────────────────────────────
NEW_NAME: Final = head("➕ Новый профиль") + " — как назвать?"
# кнопка срока из мастера, данных которого уже нет (бот перезапускался, кнопка старого мастера)
STALE_DIALOG: Final = "Диалог устарел — открой создание профиля заново"
# подписи сроков: короткие у известных видов, иначе — подпись из настроек установки
PERIOD_SHORT: Final = {"day": "День", "week": "Неделя", "month": "Месяц", "year": "Год"}
FOREVER: Final = "∞"


def _devs(n: int) -> str:
    return _n_devices(n) if n else "∞ устройств"


def new_devs(name: str) -> str:
    return head(f"➕ {_e(name)}") + " — сколько устройств?"


def new_devs_other(name: str) -> str:
    """«✏️ Другое» на шаге устройств."""
    return head(f"✏️ {_e(name)}") + " — сколько устройств?\n\nПришли число; 0 — без лимита"


def new_traffic(name: str, devs: int) -> str:
    return (head(f"➕ {_e(name)}", meta=[_devs(devs)])
            + " — сколько трафика в месяц?\nЛимит общий на все устройства")


def new_traffic_other(name: str, devs: int) -> str:
    """«✏️ Другое» на шаге трафика."""
    return (head(f"✏️ {_e(name)}", meta=[_devs(devs)])
            + " — сколько трафика в месяц?\n\nПришли число ГБ; 0 — без лимита")


def new_period(name: str, devs: int, gb_limit: int) -> str:
    t = f"{gb_limit} ГБ" if gb_limit else "∞ ГБ"
    return head(f"➕ {_e(name)}", meta=[_devs(devs), t]) + " — срок подписки?"


def period_label(kind: str, label: str) -> str:
    """Подпись кнопки срока: короткая у известного вида, иначе — подпись установки, нет и её — код вида."""
    return PERIOD_SHORT.get(kind) or label or kind


def unknown_kind(kind: str) -> str:
    """Вида периода нет в настройках установки (их сменили, пока шёл мастер)."""
    return f"Неизвестный период: {kind}"


# ── приглашение ──────────────────────────────────────────────────────────────
SEND: Final = "📤 Отправить"
COPY: Final = "📋 Скопировать"
TO_CARD: Final = "👤 В карточку"
REISSUED: Final = "Приглашение перевыпущено"
ACTIVE: Final = "Пользователь уже активирован — инвайт не нужен"

INVITE_FORWARD_TEMPLATE: Final = (
    "Привет! Тебе открыт доступ в свободный интернет 🎉\n"
    "Жми ссылку и «Запустить» — дальше подскажу\n"
    "{link}"
)


def invite_plain(link: str) -> str:
    """Текст для пересылки — его же несут кнопки «📤 Отправить» и «📋 Скопировать»."""
    return INVITE_FORWARD_TEMPLATE.format(link=link)


def invite_screen(clock: Clock, link: str, name: str, *, device_limit: int, traffic_limit: int,
                  end: Moment | None, new: bool) -> str:
    """Приглашение одним сообщением: текст для пересылки, черта, чьё оно — имя без ссылки (в карточку ведёт
    кнопка), пределы и срок. `new` — только что заведённый профиль; иначе — перевыпуск, прежний код погашен."""
    t = f"{volume(traffic_limit)} в месяц" if traffic_limit else "∞ ГБ в месяц"
    till = f"до {clock.date(end)}" if end is not None else "бессрочно"
    who = _e(name)
    said = (f"☝️ Отправь приглашение владельцу профиля {who} — по нему откроется профиль:" if new
            else f"☝️ Новое приглашение для профиля {who} — отправь его владельцу, прежнее больше не работает:")
    return f"{invite_plain(link)}\n—\n{said}\n{_devs(device_limit)} · {t} · {till}"


# ── удаление ─────────────────────────────────────────────────────────────────
DELETE_DO: Final = "🗑 Удалить"
RETRY: Final = "🔁 Повторить"
ADMIN_UNDELETABLE: Final = "Профиль администратора нельзя удалить"
DELETE_PARTIAL_TOAST: Final = "AWG не ответил — профиль не удалён"

# переданное устройство: (имя держателя, номер его аккаунта Telegram — 0, если нет, короткое имя, имя устройства)
Lent = tuple[str, int, str, str]


def delete_ask(name: str, n_devices: int, lent: Sequence[Lent]) -> str:
    """«🗑 Удалить профиль Ксюша?» и последствия: ссылки устройств и держатели переданных."""
    lines = [f"🗑 Удалить профиль {_e(name)}?"]
    if n_devices:
        word = plural_ru(n_devices, "устройством", "устройствами", "устройствами")
        them = "его ссылка перестанет" if n_devices == 1 else "их ссылки перестанут"
        lines.append(f"Вместе с {n_devices} {word} — {them} работать" + (";" if lent else ""))
    for holder, tg_id, handle, device in lent:
        lines.append(f"профиль {tg_link(holder, tg_id, handle)} потеряет доступ к переданному устройству "
                     f"«{_e(device)}»")
    return "\n".join(lines)


def deleted_note(name: str, n_devices: int) -> str:
    if not n_devices:
        return f"🗑 Профиль {_e(name)} удалён"
    word = plural_ru(n_devices, "устройством", "устройствами", "устройствами")
    return f"🗑 Профиль {_e(name)} удалён вместе с {n_devices} {word}"


def delete_partial(name: str, kept: Sequence[str]) -> str:
    """Профиль не удалён: AWG не снял часть устройств — без этого доступ по ним остался бы."""
    names = ", ".join(f"«{_e(x)}»" for x in kept)
    word = "устройство" if len(kept) == 1 else "устройства"
    them = "нему" if len(kept) == 1 else "ним"
    return (f"⚠️ Профиль {_e(name)} не удалён: AWG не снял {word} {names} — без этого доступ "
            f"по {them} остался бы. Проверь, отвечает ли AWG («🔁 Перезапуск AWG» в «🔧 Сервис»), и повтори")


__all__ = ["ACTIVE", "ADMIN_UNDELETABLE", "COPY", "DELETE_DO", "DELETE_PARTIAL_TOAST", "FOREVER",
           "INVITE_FORWARD_TEMPLATE", "Lent", "NEW_NAME", "PERIOD_SHORT", "REISSUED", "RETRY", "SEND", "STALE_DIALOG",
           "TO_CARD", "delete_ask", "delete_partial", "deleted_note", "invite_plain", "invite_screen", "new_devs",
           "new_devs_other", "new_period", "new_traffic", "new_traffic_other", "period_label", "unknown_kind"]
