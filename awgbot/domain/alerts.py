"""
alerts.py — гистерезис алертов по стрикам, общий для основного бота и агента.

Алерт — после N плохих замеров ПОДРЯД, отбой — после N хороших; счётчики с
потолком (выше порога они ничего не решают, а без потолка каждый спокойный
тик был бы записью на диск). «Взведён» переключается только ПОСЛЕ доставки
(Notification.on_sent): запись до отправки давала одинокий отбой — сеть падает
вместе с бедой, алерт не улетал, а «✅ снова в норме» приходил первым и
единственным словом.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.domain.services.types import Notification


def armer(db, armed_key: str, value: str):
    """Отложенная отметка «алерт показан» — её ставит рассылка по факту доставки."""
    def _mark() -> None:
        db.set_state(armed_key, value)
    return _mark


def streak_alert(db, keys: tuple[str, str, str], bad: bool | None, streak: int,
                 on_text: str, off_text: str, *, loud: bool = True, critical: bool = True,
                 chat_id: int | None = None, kind_on: str = "", kind_off: str = "",
                 variant: str = "") -> list[Notification]:
    """keys — (счётчик плохих, счётчик хороших, «взведён»). None не двигает
    счётчики: «не смог посмотреть» — не норма и не отказ. kind_on и kind_off —
    события тревоги и отбоя из каталога, variant — общий у обоих (какой ресурс):
    что измеряют, знает вызывающий."""
    if bad is None:
        return []
    hi_key, lo_key, armed_key = keys
    hi = int(db.get_state(hi_key) or 0)
    lo = int(db.get_state(lo_key) or 0)
    armed = db.get_state(armed_key) == "1"
    to = config.ADMIN_ID if chat_id is None else chat_id
    notes: list[Notification] = []
    if bad:
        hi, lo = min(hi + 1, streak), 0
        if hi >= streak and not armed:
            kind = kind_on
            notes.append(Notification(to, on_text, force_sound=loud, critical=critical,
                                      on_sent=armer(db, armed_key, "1"), kind=kind, variant=variant))
    else:
        lo, hi = min(lo + 1, streak), 0
        if lo >= streak and armed:
            kind = kind_off
            notes.append(Notification(to, off_text, on_sent=armer(db, armed_key, "0"),
                                      kind=kind, variant=variant if kind else ""))
    db.set_state(hi_key, str(hi))
    db.set_state(lo_key, str(lo))
    return notes


__all__ = ["streak_alert", "armer"]
