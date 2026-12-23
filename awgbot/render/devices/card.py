"""card.py — слова карточки устройства, общие у ролей: шапка со значком и стороной передачи, строка связи и расхода,
видимая смотрящему причина закрытия, приглашение другу в ожидании, подписи кнопок карточки и всплывашки снятия своей
блокировки.

Причина на карточке одна — первая по порядку таблицы (`_BLOCKED`) из тех, что агент отдал смотрящему
(`Closure.reasons`): тихую блокировку администратора владелец и держатель не видят, и слов у неё здесь нет. Расход
меряется против своего предела устройства, без него — против предела профиля-владельца; обоих нет — «безлимит».
Давность связи — по часам показа: до часа минутами, до суток часами, вторые сутки — «вчера», дальше дата. Имена
экранируются здесь.
"""
from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import AbstractSet, Final

from awgbot.proto.types import Moment
from awgbot.render import person
from awgbot.render.blocks import device_reasons
from awgbot.render.devices.terms import NO_OWNER, manual
from awgbot.render.panel.client import RF_NAME
from awgbot.render.textfmt.base import sub_line, updown_brief
from awgbot.render.clock import Clock
from awgbot.render.issue import UNMANAGED_LINE
from awgbot.render.person import Person
from awgbot.render.units import amount, unit_for, volume

NAME: Final = "✏️ Имя"
TRAFFIC: Final = "✏️ Лимит трафика"
TRANSFER: Final = "👤 Передать другу"
REINVITE: Final = "🔁 Приглашение"

UNBLOCKED: Final = "Разблокировано"
# и своей блокировки нет, и осталась только скрытая от смотрящего: слова одни, иначе отказ выдал бы скрытую причину
NOT_BLOCKED: Final = "Ты не блокировал это устройство"

PENDING_LINE: Final = "⏳ приглашение другу ждёт активации"
PENDING_BLOCKED: Final = f"{PENDING_LINE} — когда примет, устройство разблокируется"
BY_ME: Final = "тобой"
_BLOCKED: Final = {
    "user": BY_ME,
    "admin_notified": "администратором",
    "expiry": "подписка истекла",
    "traffic_device": "исчерпан лимит устройства",
    "traffic_profile": "исчерпан лимит профиля",
    "paused": "подписка на паузе",
}


@dataclass(frozen=True)
class Facts:
    """Что карточка говорит об устройстве."""
    name: str                       # имя для показа
    icon: str                       # значок состояния (`device_label.icon`)
    online: bool
    seen: Moment | None             # последнее рукопожатие; `None` — не подключалось
    used: int                       # расход за месяц, байт
    limit: int                      # свой предел устройства; 0 — нет
    profile_limit: int              # предел профиля-владельца; 0 — нет
    reasons: AbstractSet[str]       # причины закрытия, видимые смотрящему
    handover: bool                  # код передачи выпущен и не предъявлен
    keyed: bool                     # закрытый ключ у сервера есть


def reason(reasons: AbstractSet[str]) -> str:
    """Причина, которую карточка называет: первая по порядку таблицы; нет видимых — пусто."""
    return next((code for code in _BLOCKED if code in reasons), "")


def ago(clock: Clock, at: Moment) -> str:
    """«5 мин назад», «3 ч назад», «вчера», дальше — дата."""
    age = int(clock.elapsed(at))
    if age < 3600:
        return f"{max(1, age // 60)} мин назад"
    if age < 86400:
        return f"{age // 3600} ч назад"
    if age < 2 * 86400:
        return "вчера"
    return clock.date(at)


def _of(used: int, limit: int) -> str:
    """«3,2 из 10 ГБ» — единица по пределу."""
    unit, ub = unit_for(limit)
    return f"{amount(used, ub)} из {amount(limit, ub)} {unit}"


def _state(clock: Clock, f: Facts, owner_name: str = "") -> str:
    if f.online:
        seen = "Был в сети только что"
    elif f.seen is None:
        seen = "Не подключался"
    else:
        seen = f"Был в сети {ago(clock, f.seen)}"
    if f.limit:
        usage = f"{_of(f.used, f.limit)} (лимит устройства)"
    elif f.profile_limit:
        whose = f" {escape(owner_name)}" if owner_name else ""
        usage = f"{_of(f.used, f.profile_limit)} (лимит профиля{whose})"
    else:
        usage = f"{volume(f.used)} (безлимит)"
    return f"{seen} · 📊 {usage}"


def _blocked(f: Facts, by_user: str) -> str:
    code = reason(f.reasons)
    if not code:
        return ""
    return f"⛔ Заблокировано: {by_user if code == 'user' else _BLOCKED[code]}"


def _head(f: Facts, tail: str = "") -> str:
    return f"{f.icon} <b>{escape(f.name)}</b>{tail}"


def _lines(*lines: str) -> str:
    return "\n".join(line for line in lines if line)


def own(clock: Clock, f: Facts) -> str:
    """Своё устройство у владельца."""
    waits = PENDING_BLOCKED if "user" in f.reasons and "admin_notified" not in f.reasons else PENDING_LINE
    return _lines(_head(f), _state(clock, f), _blocked(f, BY_ME), waits if f.handover else "",
                  "" if f.keyed else UNMANAGED_LINE)


def lent(clock: Clock, f: Facts, holder: Person) -> str:
    """Своё устройство, переданное другу: им управляет держатель, его блокировка — «профилем …»."""
    by = f"профилем {person.link(holder)}"
    return _lines(_head(f, f" · управляется {by}"), _state(clock, f), _blocked(f, by))


def held(clock: Clock, f: Facts, owner: Person) -> str:
    """Устройство от друга у держателя: предел профиля — владельца, по имени."""
    return _lines(_head(f, f" · от профиля {person.link(owner)}"), _state(clock, f, owner.name), _blocked(f, BY_ME))


# ── карточка администратора: все причины, сторона передачи, строка доступа через шлюзы ──────────────────────────────
MOVE: Final = "🔀 Передать"
UNMANAGED_ADMIN: Final = "✳️ Добавлено не ботом — данных для подключения нет: удали и добавь заново"


@dataclass(frozen=True)
class AdminFacts:
    """Что карточка администратора говорит об устройстве."""
    name: str
    address: str
    owner: str                      # HTML: ссылка на карточку профиля или своё имя; пусто — без профиля
    online: bool
    seen: Moment | None
    rx: int                         # за месяц, байт
    tx: int
    limit: int                      # свой предел устройства; 0 — нет
    profile_limit: int              # предел профиля-владельца; 0 — нет
    rf: int | None                  # трафик через шлюзы за месяц; `None` — строки нет
    reasons: AbstractSet[str]       # все причины закрытия: администратору агент отдаёт и скрытые от владельца
    holder: Person | None           # держатель переданного
    handover: bool
    keyed: bool


def _icon(f: AdminFacts) -> str:
    if f.reasons:
        return "⏸️ " if set(f.reasons) == {"paused"} else "⛔ "
    if f.keyed and f.handover:
        return "⏳ "
    if f.keyed and f.holder is not None:
        return "📲 "
    return "📱 " if f.owner else "❓"


def _usage(f: AdminFacts) -> str:
    used = f.rx + f.tx
    arrows = f" {updown_brief(f.rx, f.tx)}" if used else ""
    if f.limit:
        return f"{amount(used, unit_for(f.limit)[1])} из {volume(f.limit)}{arrows}"
    if f.profile_limit:
        return f"{amount(used, unit_for(f.profile_limit)[1])} из {volume(f.profile_limit)}{arrows}, лимит профиля"
    return f"{volume(used)}{arrows}" if used else "0 ГБ"


def _extra(f: AdminFacts) -> str:
    held = f"👤 Передано {person.link(f.holder)}" if f.holder is not None else ""
    if f.reasons:
        # при переданном — автоматическая причина через двоеточие, ручная — словом «кем»
        sep = ": " if f.holder is not None and not manual(f.reasons) else " "
        said = ", ".join(device_reasons(f.reasons, for_admin=True))
        return _lines(f"⛔ Заблокировано{sep}{said}", held)
    if not f.keyed:
        return UNMANAGED_ADMIN
    # держателя у кода в ожидании ещё нет: назвать некого
    return PENDING_LINE if f.handover else held


def admin(clock: Clock, f: AdminFacts) -> str:
    """Карточка устройства у администратора."""
    if f.online:
        conn = "🟢 В сети"
    elif f.seen is None:
        conn = "🔴 Не подключался"
    else:
        conn = f"🔴 Был в сети {ago(clock, f.seen)}"
    rf = sub_line(f"🇷🇺 {RF_NAME}: {volume(f.rf)}") if f.rf is not None else ""
    extra = _extra(f)
    return (_lines(f"{_icon(f)}<b>{escape(f.name)}</b> · <code>{f.address}</code> · {f.owner or NO_OWNER}",
                   f"{conn}\n📊 {_usage(f)}", rf) + (f"\n\n{extra}" if extra else ""))


__all__ = ["AdminFacts", "BY_ME", "Facts", "MOVE", "NAME", "NOT_BLOCKED", "PENDING_BLOCKED", "PENDING_LINE", "REINVITE",
           "TRAFFIC", "TRANSFER", "UNBLOCKED", "UNMANAGED_ADMIN", "admin", "ago", "held", "lent", "own", "reason"]
