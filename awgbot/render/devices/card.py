"""card.py — слова карточки устройства. У пользователя и гостя — путь, строка состояния и таблица фактов: расход, доступ
через шлюзы, сторона передачи, видимая смотрящему причина закрытия, приглашение другу в ожидании; у администратора — то
же с адресом и всеми причинами сразу. Подписи кнопок карточки, глаголы строк и всплывашки. Слова-кнопки приходят готовыми.

У пользователя и гостя причина на карточке одна — первая по порядку таблицы (`_BLOCKED`) из тех, что агент отдал смотрящему
(`Closure.reasons`): тихую блокировку администратора владелец и держатель не видят, и слов у неё здесь нет. Расход
меряется против своего предела устройства, без него — против предела профиля-владельца; обоих нет — «безлимит».
Имена экранируются здесь.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from html import escape
from typing import AbstractSet, Final

from awgbot.proto.types import Moment
from awgbot.render import device_label, person
from awgbot.render.blocks import device_reasons
from awgbot.render.devices.terms import CLOSED, INVITED, USED
from awgbot.render.panel.client import RF_BUTTON, RF_NAME
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step
from awgbot.render.clock import Clock
from awgbot.render.issue import UNMANAGED_LINE
from awgbot.render.person import Person
from awgbot.render.units import Split, amount, unit_for, updown, volume

NAME: Final = "✏️ Имя"

# строки таблицы и глаголы в них
LIMIT: Final = "лимит"
RF_ON, RF_OFF = "включить", "выключить"
PAUSED: Final = "⏸️ Заблокировано"
AGAIN: Final = "новое"
LENT: Final = "👤 Передано"

UNBLOCKED: Final = "Разблокировано"
# и своей блокировки нет, и осталась только скрытая от смотрящего: слова одни, иначе отказ выдал бы скрытую причину
NOT_BLOCKED: Final = "Ты не блокировал это устройство"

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


def _of(used: int, limit: int) -> str:
    """«3,2 из 10 ГБ» — единица одна на оба числа."""
    unit, ub = unit_for(used, limit)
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
    return _page(steps, clock, f, [_used(f, tune), (LENT, who), *_closed(f, f"профилем {who}")], actions)


def held(steps: Sequence[Step], clock: Clock, f: Facts, actions: str, owner: Person) -> str:
    """От друга у держателя: предел профиля — владельца."""
    return _page(steps, clock, f, [_used(f, ""), ("👤 От профиля", person.link(owner)), *_closed(f, BY_ME)], actions)


# ── карточка администратора: адрес, все причины, сторона передачи ────────────────────────────────────────────────────
MOVE: Final = "🔀 Передать"
ADDRESS: Final = "Адрес"
# устройство-шлюз без слота — двойник в окне переезда профилей: действия над ним агент отклонил бы
TWIN: Final = "Это устройство — шлюз РФ-доступа; пока идёт переезд, управлять им нельзя"
UNMANAGED_ADMIN: Final = "✳️ Добавлено не ботом — данных для подключения нет: удали и добавь заново"


@dataclass(frozen=True)
class AdminFacts:
    """Что карточка администратора говорит об устройстве."""
    name: str
    address: str
    owned: bool                     # владелец есть
    online: bool
    seen: Moment | None
    used: int                       # расход за месяц, байт
    limit: int                      # свой предел устройства; 0 — нет
    profile_limit: int              # предел профиля-владельца; 0 — нет
    rf: int | None                  # из расхода — через шлюзы; `None` — строки нет
    reasons: AbstractSet[str]       # все причины закрытия: администратору агент отдаёт и скрытые от владельца
    holder: Person | None           # держатель переданного
    handover: bool
    keyed: bool
    split: Split | None = None      # расход частями ↑ и ↓; `None` — без разбивки


def _icon(f: AdminFacts) -> str:
    if f.reasons:
        return "⏸️" if _only_paused(f) else "⛔"
    if f.keyed and f.handover:
        return "⏳"
    if f.keyed and f.holder is not None:
        return "📲"
    return "📱" if f.owned else "❓"


def _only_paused(f: AdminFacts) -> bool:
    return set(f.reasons) == {device_label.PAUSED}


def _usage(f: AdminFacts) -> str:
    """Расход из предела; разбивка — в единице этой пары, до пометки «лимит профиля»."""
    of = f.limit or f.profile_limit
    if not of:
        return volume(f.used) + updown(f.split, unit_for(f.used)[1])
    shown = _of(f.used, of) + updown(f.split, unit_for(f.used, of)[1])
    return shown if f.limit else f"{shown}, лимит профиля"


def admin(steps: Sequence[Step], clock: Clock, f: AdminFacts, actions: str, *, tune: str) -> str:
    """Карточка устройства у администратора; `steps` — путь вместе с ней."""
    rows = [(ADDRESS, f"<code>{escape(f.address)}</code>"), (USED, _and(_usage(f), tune))]
    if f.rf is not None:
        rows.append((f"└ {RF_BUTTON}", volume(f.rf)))
    if f.reasons:
        rows.append((PAUSED if _only_paused(f) else CLOSED, ", ".join(device_reasons(f.reasons, for_admin=True))))
    if f.handover:
        rows.append((INVITED, "ждёт активации"))      # держателя у кода в ожидании ещё нет: назвать некого
    elif f.holder is not None:
        rows.append((LENT, person.link(f.holder)))
    seen = device_label.seen(clock, online=f.online, last=f.seen)
    return "".join([rich.path(*steps), rich.para(f"{_icon(f)} <b>{escape(f.name)}</b> {'🟢' if f.online else '🔴'} {seen}"),
                    rich.facts(rows), "" if f.keyed else rich.para(UNMANAGED_ADMIN), actions])


def twin(steps: Sequence[Step], clock: Clock, f: AdminFacts) -> str:
    """Устройство-шлюз без слота у администратора: связь, адрес и расход — без пределов, причин и кнопок."""
    seen = device_label.seen(clock, online=f.online, last=f.seen)
    rows = [(ADDRESS, f"<code>{escape(f.address)}</code>"), (USED, volume(f.used) + updown(f.split, unit_for(f.used)[1]))]
    return "".join([rich.path(*steps),
                    rich.para(f"{device_label.GATEWAY} <b>{escape(f.name)}</b> {'🟢' if f.online else '🔴'} {seen}"),
                    rich.facts(rows), rich.para(TWIN)])


__all__ = ["ADDRESS", "AGAIN", "AdminFacts", "BY_ME", "Facts", "LENT", "LIMIT", "MOVE", "NAME", "NOT_BLOCKED", "RF_OFF", "RF_ON",
           "TWIN", "UNBLOCKED", "UNBLOCKS_THEN", "UNMANAGED_ADMIN", "admin", "held", "lent", "own", "reason", "rf_said", "twin"]
