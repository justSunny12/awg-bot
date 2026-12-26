"""card.py — слова карточки профиля у администратора: путь, шапка (имя ссылкой на учётку Telegram и связь), почему нет
доступа, таблица условий с правкой у своей строки, таблица устройств.

Строки собираются из простых значений, которые обработчик берёт из ответов агента; слова-кнопки, двери и ряды приходят
готовыми, имена — экранированными.

Почему нет доступа — одной строкой под шапкой: ручная блокировка, иначе исчерпан предел трафика, пауза или подписка истекла
(причину поставил такт сроков; конец, прошедший до такта, говорит строка подписки). Прочее, чем профиль закрыт заодно, видно
значком у своей строки таблицы: карточка с двумя причинами не выше карточки с одной.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import AbstractSet, Final

from awgbot.proto.types import Moment
from awgbot.render.blocks import NOTIFIED, SILENT
from awgbot.render.clock import INFINITY, Clock
from awgbot.render.panel.client import RF_NAME
from awgbot.render.profiles import kinds
from awgbot.render.profiles.roster import spent
from awgbot.render.profiles.terms import PERIOD, SEATS, SUB, TRAFFIC
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step
from awgbot.render.timeutil import left_brief
from awgbot.render.units import Split, unit_for, updown, volume

# строки таблицы сверх общих разделу (`terms`)
PAUSE: Final = "⏸️ Дней паузы"
RF: Final = f"🇷🇺 {RF_NAME}"
MIGRATION: Final = "🚚 Переезд"
# правка у своей строки
LIFT: Final = "снять"
RF_SET: Final = "настроить"
# ряды под таблицами
NAME: Final = "✏️ Имя"
REINVITE: Final = "🔁 Новое приглашение"
DELETE: Final = "🗑 Удалить"

# почему доступа нет
TRAFFIC_EXHAUSTED: Final = "⛔ Лимит трафика исчерпан — доступа нет"
PAUSED: Final = "⏸️ Подписка на паузе — доступа нет"
EXPIRED: Final = "🔴 Подписка истекла — доступа нет"
BLOCKED: Final = "⛔ Заблокирован"             # закрыть профиль может только администратор
_WHY: Final = {"traffic_profile": TRAFFIC_EXHAUSTED, "paused": PAUSED, "expiry": EXPIRED}

_KIND_OF_CAP: Final = {"year": "годовой", "month": "ежемесячной"}    # счёт паузы бывает только у них


@dataclass(frozen=True)
class SubFacts:
    """Подписка профиля: поля `Sub` и идущая приостановка."""
    kind: str | None
    start: Moment | None
    end: Moment | None                 # конец, каким он показан; `None` — бессрочная
    expired: bool
    left_s: int
    warned: bool
    pause_mode: str | None             # `None` — приостановки нет
    pause_until: Moment | None


@dataclass(frozen=True)
class Verbs:
    """Слова-кнопки у строк; пусто — кнопки у строки нет."""
    extend: str
    period: str
    lift: str
    seats: str
    traffic: str
    rf: str


def _said(value: str, verb: str) -> str:
    return f"{value} · {verb}" if verb else value


def head_line(name: str, *, pending: bool, online: bool) -> str:
    """«👤 Имя 🟢 онлайн» (`name` — ссылкой, уже экранировано); ни разу не входил — «ждёт активации»: «офлайн» вводил бы
    в заблуждение."""
    state = "⏳ ждёт активации" if pending else "🟢 онлайн" if online else "🔴 офлайн"
    return f"👤 <b>{name}</b> {state}"


def closed_line(reasons: AbstractSet[str]) -> str:
    """Почему доступа нет, жирным; доступ есть — пусто."""
    silent, told = SILENT in reasons, NOTIFIED in reasons
    if silent or told:
        said = f"{BLOCKED} · {'с уведомлением и без' if silent and told else 'без уведомления' if silent else 'с уведомлением'}"
    else:
        said = next((line for code, line in _WHY.items() if code in reasons), "")
    return f"<b>{said}</b>" if said else ""


def sub_value(clock: Clock, s: SubFacts) -> str:
    """«🟢 18 дн.», «🟡 2 дн.» — истекает, «🔴 истекла», «🟢 бессрочная», «⏸️ до 22.09». Дату конца говорит следующая
    строка — «Период»: повторять её здесь — лишняя строка экрана."""
    if s.pause_mode == "user":
        return "⏸️ " + (f"до {clock.date(s.pause_until)}" if s.pause_until else "на паузе")
    if s.pause_mode is not None:
        return "⏸️ на паузе"
    if s.end is None:
        return "🟢 бессрочная"
    if s.expired:
        return "🔴 истекла"
    return f"{'🟡' if s.warned else '🟢'} {left_brief(s.left_s)}"


def period_value(clock: Clock, s: SubFacts) -> str:
    """«15.09 → 15.10 · месяц», в последний месяц — со временем конца; начала нет — «до 15.10 · месяц»; конца нет — «бессрочно»."""
    if s.end is None:
        return "бессрочно"
    end = clock.date(s.end) if s.expired else clock.end_bare(s.end)
    span = f"до {end}" if s.start is None else f"{clock.date(s.start)} → {end}"
    return _said(span, kinds.nominative(s.kind))


def pause_value(balance: int, cap: int, kind: str | None, *, lifting: bool) -> str:
    """«4 из 24»; счёт, доставшийся от прежнего вида подписки, больше потолка — «30 (максимум …)». Счёт бывает только у
    годовой и ежемесячной: у прочих строки нет. Потолок выключен настройкой (ноль): пустой счёт — строки нет, оставшийся —
    одно число: «из 0» читалось бы как ошибка. Паузу можно снять (`lifting`) — строка есть всегда: кнопка — в ней."""
    if kind not in _KIND_OF_CAP or cap == 0:
        return str(balance) if lifting or (balance and kind in _KIND_OF_CAP) else ""
    if balance > cap:
        return f"{balance} (максимум {_KIND_OF_CAP[kind]} подписки — {cap})"
    return f"{balance} из {cap}"


def seats_value(used: int, limit: int) -> str:
    """«2 из 3», «2 из ∞»; занято больше предела — предупреждением."""
    if limit and used > limit:
        return f"⚠️ {used} из {limit}, новое не добавить"
    return f"{used} из {limit or INFINITY}"


def traffic_value(used: int, limit: int, bonus: int, *, over: bool, split: Split | None = None) -> str:
    """Расход месяца из предела; `over` — им профиль и закрыт; `split` — разбивка ↑ и ↓ в единице расхода."""
    return ("⛔ " if over else "") + spent(used, limit, bonus) + updown(split, unit_for(used, limit)[1])


def rf_value(on: int, total: int, used: int) -> str:
    """«вкл на 2 из 3 · 2,1 ГБ» — ноль тоже: видно, что учёт не идёт."""
    state = "выкл" if not on else "вкл на всех" if on >= total else f"вкл на {on} из {total}"
    return f"{state} · {volume(used)}"


def rf_past(used: int, *, allowed: bool) -> str:
    """Доступа у профиля сейчас нет, а расход за месяц есть: не разрешён или выключен весь."""
    return f"{'выкл' if allowed else 'не разрешён'} · {volume(used)}"


def migration_value(moved: int, live: int) -> str:
    return f"{moved} из {live} недавно активных устройств"


def terms(verbs: Verbs, *, sub: str, period: str, pause: str, seats: str, traffic: str, rf: str, migration: str) -> str:
    """Таблица условий; пустое значение — строки нет."""
    rows = ((SUB, sub, verbs.extend), (PERIOD, period, verbs.period), (PAUSE, pause, verbs.lift),
            (SEATS, seats, verbs.seats), (TRAFFIC, traffic, verbs.traffic), (RF, rf, verbs.rf), (MIGRATION, migration, ""))
    return rich.facts((label, _said(value, verb)) for label, value, verb in rows if value)


def card(steps: Sequence[Step], head: str, closed: str, terms: str, devices: Iterable[tuple[str, str]],
         actions: str) -> str:
    """Карточка целиком; `devices` — строки «дверь | связь или у кого», `actions` — ряды под ними."""
    return "".join([rich.path(*steps), rich.para(head, *filter(None, [closed])), terms, rich.facts(devices), actions])


def more(n: int) -> str:
    """Устройств сверх показанных."""
    return f"ещё {n}"


__all__ = ["BLOCKED", "DELETE", "EXPIRED", "LIFT", "MIGRATION", "NAME", "PAUSE", "PAUSED", 
           "REINVITE", "RF", "RF_SET", "SubFacts", "TRAFFIC_EXHAUSTED", "Verbs", "card",
           "closed_line", "head_line", "migration_value", "more", "pause_value", "period_value", "rf_past", "rf_value",
           "seats_value", "sub_value", "terms", "traffic_value"]
