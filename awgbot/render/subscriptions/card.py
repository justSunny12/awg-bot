"""card.py — слова экрана «💳 Подписка» пользователя: вид и статус, период и остаток, пауза (счёт дней и правила или
идущая), что входит в подписку.

Статус — одно слово, от самого сильного: пауза (своя или администратора), истекла, истекает (о скором конце уже
предупреждали), иначе активна или приостановлена администратором. Почему закрыт доступ из-за трафика — на главной,
здесь этого нет: подписка от трафика не меняется.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.panel.client import RF_NAME, SUBSCRIPTION
from awgbot.render.panel.holder import ADMIN_PAUSE_STATUS
from awgbot.render.screen import details, head
from awgbot.render.timeutil import left_brief
from awgbot.render.units import plural_ru, traffic_month

EXPIRED_HINT: Final = "Продлить — у администратора"
_FOREVER: Final = "бессрочная"
_KINDS: Final = {"day": "на день", "week": "на неделю", "month": "ежемесячная", "year": "годовая"}
# потолок счёта: столько начислений держит счёт — двенадцать месячных или два годовых
_MONTH_CAP: Final = 12
_YEAR_CAP: Final = 2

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
    left_s: int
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


def _status(clock: Clock, f: Facts, now: State) -> str:
    if f.pausing is not None:
        if now == "pause_admin":
            return ADMIN_PAUSE_STATUS
        return "⏸️ на паузе" + (f" до {clock.dt_bare(f.pausing.until)}" if f.pausing.until else "")
    if now == "expired":
        return "🔴 истекла" + (f" {clock.dt_bare(f.end)}" if f.end else "")
    if now == "expiring":
        return f"🟡 истекает через {left_brief(f.left_s)}"
    return "🔴 приостановлена" if f.blocked else "🟢 активна"


def _period(clock: Clock, f: Facts, now: State) -> str:
    """«📅 15.09 → 15.10 12:00 (UTC+5) · ост. 30 дн.»; начала нет — «📅 до …»; без срока и у истёкшей (конец —
    в статусе) — пусто."""
    if f.end is None or now == "expired":
        return ""
    dates = clock.period(f.start, f.end) if f.start else f"до {clock.dt(f.end)}"
    left = f" · ост. {left_brief(f.left_s)}" if now == "active" else ""
    return f"📅 {dates}{left}"


def _pause(clock: Clock, f: Facts, now: State, month_days: int, year_days: int) -> list[str]:
    """Своя идущая пауза или счёт дней с правилами; истёкшей, бессрочной и паузе администратора — ничего."""
    if f.pausing is not None and now == "pause_user":
        p = f.pausing
        until = f" по {clock.dt_bare(p.until)}" if p.until else ""
        return [f"⏸️ Приостановка с {clock.date(p.since)}{until} · прошло {p.used}/{p.reserved} дн.",
                "       При снятии неизрасходованные дни вернутся на счёт"]
    if now not in ("active", "expiring"):
        return []
    return [f"⏸️ Приостановка: {f.balance} дн. доступно",
            details("Дни приостановки копятся за продление подписки:\n"
                    f"на месяц вовремя — +{month_days} дн. (макс. {_MONTH_CAP * month_days});\n"
                    f"на год — +{year_days} дн. (макс. {_YEAR_CAP * year_days})")]


def terms_line(traffic: int, devices: int, rf: bool) -> str:
    """«В подписке: 50 ГБ в месяц · до 3 устройств · 🇷🇺 РФ-доступ»; без предела — «∞»."""
    seats = f"до {devices} {plural_ru(devices, 'устройства', 'устройств', 'устройств')}" if devices else "∞ устройств"
    return " · ".join(["В подписке: " + traffic_month(traffic), seats] + ([f"🇷🇺 {RF_NAME}"] if rf else []))


def card(clock: Clock, f: Facts, *, month_days: int, year_days: int, terms: str) -> str:
    now = state(f)
    kind = _FOREVER if f.end is None and not f.expired else _KINDS.get(f.kind or "", "")
    lines = [head(SUBSCRIPTION, value=" · ".join(w for w in (kind, _status(clock, f, now)) if w))]
    period = _period(clock, f, now)
    if period:
        lines.append(period)
    if now == "expired":
        lines.append(EXPIRED_HINT)
    pause = _pause(clock, f, now, month_days, year_days)
    if pause:
        lines += ["", *pause]
    return "\n".join([*lines, "", terms])


__all__ = ["EXPIRED_HINT", "Facts", "Pausing", "State", "card", "state", "terms_line"]
