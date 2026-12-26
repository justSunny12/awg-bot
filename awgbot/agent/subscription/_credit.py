"""_credit.py — счёт дней приостановки: начисление при оплате периода.

Годовая: дни года при создании на год и при каждом продлении на год (даже несвоевременном), копится до
двух таких. Ежемесячная: дни месяца за каждый своевременно оплаченный месяц (создание и продление, пока
подписка не истекла и без отсрочки в закрываемом периоде), копится до двенадцати таких. Смена вида:
остаток переносится, выше потолка нового вида не начисляется, накопленное сверх него не сгорает. День и
неделя счёт не пополняют, остаток живёт. Бессрочной останавливать нечего — счёт ноль.
"""
from __future__ import annotations

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.subscription.model import MONTHS_HELD, PAUSE_MONTH, PAUSE_YEAR, YEARS_HELD, Credit, Kind
from awgbot.agent.subscription.store import State


def credit(conf: Conf, state: State | None, kind: Kind, balance: int | None = None) -> Credit:
    """Счёт после оплаты периода `kind`; `state` — срок до оплаты (`None` — профиля или строки срока
    ещё нет). `balance` — счёт до оплаты, если он не тот, что лежит (продление на приостановке
    считает от счёта «как после снятия»)."""
    bal = balance if balance is not None else (state.pause_balance if state is not None else 0)
    year, month = int(conf.get(PAUSE_YEAR)), int(conf.get(PAUSE_MONTH))
    if kind == "year":
        add, cap = year, YEARS_HELD * year
    elif kind == "month":
        add, cap = month, MONTHS_HELD * month
        if state is not None and state.status == "expired":
            return Credit(kind=kind, before=bal, after=bal, cap=cap, reason="expired")
        if state is not None and state.grace_used:
            return Credit(kind=kind, before=bal, after=bal, cap=cap, reason="grace")
    elif kind == "never":
        return Credit(kind=kind, before=bal, after=0, cap=0, reason="none")
    else:
        return Credit(kind=kind, before=bal, after=bal, cap=0, reason="none")
    if bal >= cap:
        return Credit(kind=kind, before=bal, after=bal, cap=cap, reason="cap")
    return Credit(kind=kind, before=bal, after=min(bal + add, cap), cap=cap, reason="credited")


def available(state: State | None) -> int:
    """Сколько дней приостановки можно взять сейчас — весь счёт; ни остатком подписки, ни «максимумом
    за раз» не ограничено. Без срока — 0."""
    if state is None or not state.end:
        return 0
    return max(0, state.pause_balance)


__all__ = ["available", "credit"]
