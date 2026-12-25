"""card.py — слова экрана «💳 Подписка» пользователя: путь и таблица — вид, состояние, период, приостановка, что входит в
подписку; под ней — где продлить и как устроены дни приостановки. Слова-кнопки приходят готовыми.

Состояние — одно, от самого сильного: пауза (своя или администратора), истекла, истекает (о скором конце уже
предупреждали), иначе активна или приостановлена администратором. Почему закрыт доступ из-за трафика — на главной,
здесь этого нет: подписка от трафика не меняется.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.panel.client import RENEW, RF_BUTTON
from awgbot.render.panel.holder import ADMIN_PAUSE_STATUS
from awgbot.render.subscriptions.terms import STATE
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step
from awgbot.render.units import plural_ru, traffic_month

# строки таблицы и глаголы в них
KIND: Final = "Вид"
PERIOD: Final = "📅 Период"
PAUSE: Final = "⏸️ Приостановка"
TERMS: Final = "В подписке"
TAKE: Final = "взять паузу"
LIFT: Final = "снять"

_FOREVER: Final = "бессрочная"
_KINDS: Final = {"day": "на день", "week": "на неделю", "month": "ежемесячная", "year": "годовая"}
# потолок счёта: столько начислений держит счёт — двенадцать ежемесячных или два годовых
_MONTH_CAP: Final = 12
_YEAR_CAP: Final = 2
_MOVES: Final = "конец сдвинется на дни паузы"
RETURNS: Final = "При снятии неизрасходованные дни вернутся на счёт"

State = Literal["pause_user", "pause_admin", "expired", "forever", "expiring", "active"]


@dataclass(frozen=True)
class Pausing:
    """Идущая пауза: чья, с какого и до какого момента, сколько дней прошло и взято."""
    own: bool
    since: Moment
    until: Moment | None
    used: int
    reserved: int


@dataclass(frozen=True)
class Facts:
    """Подписка для экрана: поля `Sub`, идущая пауза и видимая человеку блокировка администратора."""
    kind: str | None
    start: Moment | None
    end: Moment | None
    expired: bool
    warned: bool
    pausing: Pausing | None
    balance: int
    blocked: bool


def state(f: Facts) -> State:
    if f.pausing is not None:
        return "pause_user" if f.pausing.own else "pause_admin"
    if f.expired:
        return "expired"
    if f.end is None:
        return "forever"
    return "expiring" if f.warned else "active"


def _state(clock: Clock, f: Facts, now: State) -> str:
    if now == "pause_admin":
        return ADMIN_PAUSE_STATUS
    if f.pausing is not None:
        return "⏸️ на паузе" + (f" до {clock.tg_dt(f.pausing.until)}" if f.pausing.until else "")
    if now == "expired":
        return "🔴 истекла" + (f" {clock.tg_dt(f.end)}" if f.end else "")
    if now == "expiring" and f.end:
        return f"🟡 истекает {clock.tg_r(f.end)}"
    if f.blocked:
        return "🔴 приостановлена"
    return "🟢 активна" + (f" · закончится {clock.tg_r(f.end)}" if f.end else "")


def _period(clock: Clock, f: Facts) -> str:
    """«15.09 → 15.10 12:00»; начала нет — «до …»; на паузе конец ещё сдвинется — числом он был бы неправдой."""
    if f.end is None:
        return ""
    if f.pausing is not None:
        return f"с {clock.tg_d(f.start)}, {_MOVES}" if f.start else _MOVES
    return f"{clock.tg_d(f.start)} → {clock.tg_dt(f.end)}" if f.start else f"до {clock.tg_dt(f.end)}"


def _pause(clock: Clock, f: Facts, now: State, act: str) -> str:
    """Своя идущая пауза или счёт дней; истёкшей, бессрочной и паузе администратора — ничего."""
    if now == "pause_user" and f.pausing is not None:
        p = f.pausing
        said = f"с {clock.tg_d(p.since)} · прошло {p.used} из {p.reserved} дн."
    elif now in ("active", "expiring"):
        said = f"{f.balance} дн. доступно"
    else:
        return ""
    return f"{said} · {act}" if act else said


def _note(now: State, month_days: int, year_days: int) -> str:
    """Пояснение раскрываемой цитатой: что будет с днями паузы или откуда они берутся."""
    if now == "pause_user":
        return rich.quote(RETURNS, more=True)
    if now not in ("active", "expiring"):
        return ""
    return rich.quote("Дни приостановки копятся за продление подписки:",
                      f"на месяц вовремя — +{month_days} дн. (макс. {_MONTH_CAP * month_days});",
                      f"на год — +{year_days} дн. (макс. {_YEAR_CAP * year_days})", more=True)


def terms(traffic: int, devices: int, rf: bool) -> str:
    """«50 ГБ в месяц · до 3 устройств · 🇷🇺 РФ-доступ»; без предела — «∞»."""
    seats = f"до {devices} {plural_ru(devices, 'устройства', 'устройств', 'устройств')}" if devices else "∞ устройств"
    return " · ".join([traffic_month(traffic), seats] + ([RF_BUTTON] if rf else []))


def card(steps: Sequence[Step], clock: Clock, f: Facts, *, month_days: int, year_days: int, terms: str, act: str) -> str:
    """`act` — слово-кнопка у приостановки: взять паузу или снять свою; нечего — пусто."""
    now = state(f)
    kind = _FOREVER if f.end is None and not f.expired else _KINDS.get(f.kind or "", "")
    rows = [(KIND, kind), (STATE, _state(clock, f, now)), (PERIOD, _period(clock, f)), (PAUSE, _pause(clock, f, now, act)),
            (TERMS, terms)]
    return "".join([rich.path(*steps), rich.facts(r for r in rows if r[1]), rich.para(RENEW) if now == "expired" else "",
                    _note(now, month_days, year_days)])


__all__ = ["Facts", "KIND", "LIFT", "PAUSE", "PERIOD", "Pausing", "RETURNS", "State", "TAKE", "TERMS", "card", "state", "terms"]
