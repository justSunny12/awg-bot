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


__all__ = ["BY_ME", "Facts", "NAME", "NOT_BLOCKED", "PENDING_BLOCKED", "PENDING_LINE", "REINVITE", "TRAFFIC", "TRANSFER",
           "UNBLOCKED", "ago", "held", "lent", "own", "reason"]
