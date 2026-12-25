"""card.py — слова карточки устройства. У пользователя и гостя — путь, строка состояния и таблица фактов: расход, доступ
через шлюзы, сторона передачи, видимая смотрящему причина закрытия, приглашение другу в ожидании; у администратора —
прежним видом. Подписи кнопок карточки, глаголы строк и всплывашки. Слова-кнопки приходят готовыми.

Причина на карточке одна — первая по порядку таблицы (`_BLOCKED`) из тех, что агент отдал смотрящему
(`Closure.reasons`): тихую блокировку администратора владелец и держатель не видят, и слов у неё здесь нет. Расход
меряется против своего предела устройства, без него — против предела профиля-владельца; обоих нет — «безлимит».
Давность связи у администратора — по часам показа: до часа минутами, до суток часами, вторые сутки — «вчера», дальше
дата. Имена экранируются здесь.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from html import escape
from typing import AbstractSet, Final

from awgbot.proto.types import Moment
from awgbot.render import device_label, person
from awgbot.render.blocks import device_reasons
from awgbot.render.devices.terms import CLOSED, NO_OWNER, USED
from awgbot.render.panel.client import RF_BUTTON, RF_NAME
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import sub_line, updown_brief
from awgbot.render.textfmt.fit import Step
from awgbot.render.clock import Clock
from awgbot.render.issue import UNMANAGED_LINE
from awgbot.render.person import Person
from awgbot.render.units import amount, unit_for, volume

NAME: Final = "✏️ Имя"
TRAFFIC: Final = "✏️ Лимит трафика"

# строки таблицы и глаголы в них
LIMIT: Final = "лимит"
RF_ON, RF_OFF = "включить", "выключить"
PAUSED: Final = "⏸️ Заблокировано"
INVITED: Final = "⏳ Приглашение другу"
AGAIN: Final = "новое"

UNBLOCKED: Final = "Разблокировано"
# и своей блокировки нет, и осталась только скрытая от смотрящего: слова одни, иначе отказ выдал бы скрытую причину
NOT_BLOCKED: Final = "Ты не блокировал это устройство"

PENDING_LINE: Final = "⏳ приглашение другу ждёт активации"
UNBLOCKS_THEN: Final = "🔓 Когда друг примет приглашение, устройство разблокируется"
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
    rf: bool | None = None          # доступ через шлюзы включён; `None` — профилю не разрешён или устройство не своё
    rf_used: int = 0                # из расхода — через шлюзы, байт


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


def _and(value: str, verb: str) -> str:
    return f"{value} · {verb}" if verb else value


def _used(f: Facts, tune: str) -> tuple[str, str]:
    if f.limit:
        value = f"{_of(f.used, f.limit)} (лимит устройства)"
    elif f.profile_limit:
        value = f"{_of(f.used, f.profile_limit)} (лимит профиля)"
    else:
        value = f"{volume(f.used)} (безлимит)"
    return USED, _and(value, tune)


def rf_said(on: bool) -> str:
    """Всплывашкой: «РФ-доступ: вкл»."""
    return f"{RF_NAME}: {'вкл' if on else 'выкл'}"


def _closed(f: Facts, by_user: str) -> list[tuple[str, str]]:
    code = reason(f.reasons)
    if not code:
        return []
    return [(PAUSED if code == device_label.PAUSED else CLOSED, by_user if code == "user" else _BLOCKED[code])]


def _page(steps: Sequence[Step], clock: Clock, f: Facts, rows: Iterable[tuple[str, str]], *tail: str) -> str:
    seen = device_label.seen(clock, online=f.online, last=f.seen)
    return "".join([rich.path(*steps, Step(f.name, subject=True)), rich.para(f"{f.icon} <b>{escape(f.name)}</b> {seen}"),
                    rich.facts(rows), *tail])


def own(steps: Sequence[Step], clock: Clock, f: Facts, actions: str, *, tune: str, switch: str, again: str) -> str:
    """Своё у владельца; `tune`, `switch`, `again` — слова-кнопки предела, доступа через шлюзы и нового приглашения."""
    rows = [_used(f, tune)]
    if f.rf is not None:
        rows.append((RF_BUTTON, _and(f"{'вкл' if f.rf else 'выкл'} · {volume(f.rf_used)}", switch)))
    rows += _closed(f, BY_ME)
    if f.handover:
        rows.append((INVITED, _and("ждёт активации", again)))
    unblocks = f.handover and "user" in f.reasons and "admin_notified" not in f.reasons
    return _page(steps, clock, f, rows, rich.para(UNBLOCKS_THEN) if unblocks else "",
                 "" if f.keyed else rich.para(UNMANAGED_LINE), actions)


def lent(steps: Sequence[Step], clock: Clock, f: Facts, actions: str, holder: Person, *, tune: str) -> str:
    """Своё, переданное другу: им управляет держатель, его блокировка — «профилем …»."""
    who = person.link(holder)
    return _page(steps, clock, f, [_used(f, tune), ("👤 Передано", who), *_closed(f, f"профилем {who}")], actions)


def held(steps: Sequence[Step], clock: Clock, f: Facts, actions: str, owner: Person) -> str:
    """От друга у держателя: предел профиля — владельца."""
    return _page(steps, clock, f, [_used(f, ""), ("👤 От профиля", person.link(owner)), *_closed(f, BY_ME)], actions)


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
    return "📱 " if f.owner else "❓ "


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
        said = ", ".join(device_reasons(f.reasons, for_admin=True))
        return _lines(f"⛔ Заблокировано: {said}", held)
    if not f.keyed:
        return UNMANAGED_ADMIN
    # держателя у кода в ожидании ещё нет: назвать некого
    return PENDING_LINE if f.handover else held


def _lines(*lines: str) -> str:
    return "\n".join(line for line in lines if line)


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


__all__ = ["AGAIN", "AdminFacts", "BY_ME", "Facts", "INVITED", "LIMIT", "MOVE", "NAME", "NOT_BLOCKED",
           "PENDING_LINE", "RF_OFF", "RF_ON", "TRAFFIC", "UNBLOCKED", "UNBLOCKS_THEN", "UNMANAGED_ADMIN", "admin", "ago",
           "held", "lent", "own", "reason", "rf_said"]
