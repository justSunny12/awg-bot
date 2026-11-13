"""notes.py — факты модуля подписок («кому и о чём») в события.

Модуль агента говорит только, кому и о чём: владельцу, держателю устройства,
администратору. Истечение, приближение срока, продление, приостановка и её снятие —
событиями (адресат — участник профиля или держателя; у кого аккаунта Telegram нет,
тому и прежде не писали); слова — шаблоны интерфейса.
"""
from __future__ import annotations

from awgbot.common import config, settings
from awgbot.proto import events as ev
from awgbot.util import timeutil
from awgbot.render import subscription as _render
from awgbot.domain.services import eventto
from awgbot.domain.services.types import PauseCredit
from awgbot.domain.notices.subscription import pause_credit_line
from awgbot.domain.notices.traffic import _left_label


_TXT_EXTENDED = _render.TXT_EXTENDED
_TXT_EXTENDED_FOREVER = _render.TXT_EXTENDED_FOREVER


# ── Тексты приостановки подписки (слова — render/subscription) ───────────────

def _pause_auto_ended_client(actual_days: int, new_end) -> str:
    return _render.pause_auto_ended_client(actual_days, timeutil.fmt_end_ui(new_end))


_pause_friend_started = _render.pause_friend_started
_pause_friend_ended = _render.pause_friend_ended
_pause_by_code_client = _render.pause_by_code_client


# ── перевод ──────────────────────────────────────────────────────────────────

def credit_of(c) -> PauseCredit | None:
    """Счёт приостановки ответа модуля — прежним типом."""
    return None if c is None else PauseCredit(c.kind, c.before, c.after, c.cap, c.reason)


def end_of(moment):
    """Момент ответа модуля — датой в поясе показа; без срока — `None`."""
    return timeutil.parse_iso(moment) if moment else None


def _label(minutes: int, threshold: int | None) -> str:
    """Сколько осталось — подписью достигнутого порога, если ровно на нём; проспали
    порог (осталось меньше) — словами по остатку."""
    if threshold is not None and int(minutes) >= int(threshold):
        for th, label in config.NOTIFY_THRESHOLDS_MINUTES:
            if int(th) == int(threshold):
                return label
    return _left_label(int(minutes))


def _extended(t) -> str:
    end = end_of(t.end)
    line = pause_credit_line(credit_of(t.credit))      # что стало со счётом приостановки
    return _render.extended_text(None if end is None else timeutil.fmt_end_ui(end), line)


def _credit_fields(c) -> dict:
    """Счёт приостановки после оплаты — полями события; полный размер начисления —
    той же настройкой и при тех же условиях, что у строки счёта (`pause_credit_line`)."""
    if c is None or c.kind not in ("year", "month"):
        return {}
    full = 0 if c.reason in ("expired", "grace", "cap") else (
        settings.get_int("pause.pause_max_total_days", 28) if c.kind == "year"
        else settings.get_int("pause.monthly_pause_days", 2))
    return {"credit_kind": str(c.kind), "credit_reason": str(c.reason), "credit_before": int(c.before),
            "credit_after": int(c.after), "credit_cap": int(c.cap), "credit_full": int(full)}


# как снята приостановка — вариант события о снятии: владельцу его называет сам факт,
# держателю («доступ снова активен») — вызывающий (`how`): факт модуля у всех путей один
_RESUMED = {"pause_auto_ended": "auto", "pause_ended_by_code": "email_code"}
_HOW = ("auto", "email_code", "by_admin", "by_owner")


def _ends(c) -> str:
    """Вариант продления по подписке профиля: бессрочная или до даты (держателю слова одни)."""
    return "forever" if c is not None and not getattr(c, "effective_period_end", None) else "dated"


def notes(services, tells, *, owner: bool = True, how: str = "") -> list:
    """События по фактам — в их порядке; уведомлений не возвращает (пустой список).
    `owner=False` — владельцу не говорить (на экране правки условий администратор
    выключил «уведомить»): держателям и администратору — как всегда. `how` — как снята
    приостановка (`_HOW`): вариант события держателю о снятии; у вызова без
    снятия приостановки — пусто."""
    clients: dict = {}
    devices: dict = {}

    def client(pid):
        if pid not in clients:
            clients[pid] = services.db.get_client(pid)
        return clients[pid]

    def device(did):
        if did not in devices:
            devices[did] = services.db.get_device(did)
        return devices[did]

    events = services.agent.events
    for t in tells:
        c = client(t.profile)
        profile = eventto.ref(c) if c is not None else {"id": int(t.profile), "name": ""}
        if t.to == "admin":
            if t.what == "expired":
                events.emit(ev.evt_subscription_expired, "", {"profile": profile}, actions=["do:extend"])
            else:
                events.emit(ev.evt_subscription_expires_soon, "plain",
                            {"profile": profile, "left": int(t.minutes or 0) * 60,
                             "label": _label(t.minutes or 0, t.threshold)}, actions=["do:extend"])
        elif t.to == "holder":
            d = device(t.device) if t.device is not None else None
            if d is None or not d.friend_tg_id:
                continue
            # у кого аккаунта Telegram нет — тому и прежде не писали
            to = eventto.holder(services, d)
            if to is None:
                continue
            fields = {"profile": profile, "device": eventto.ref(d)}
            if t.what == "pause_started":
                events.emit(ev.evt_subscription_paused, "", fields, to=[to])
            elif t.what == "pause_ended":
                if how not in _HOW:
                    raise ValueError(f"notes: снятие приостановки без способа снятия ({how!r})")
                events.emit(ev.evt_subscription_resumed, how, {**fields, "at": timeutil.now_iso()}, to=[to],
                            actions=[])                 # держателю — без «💳 Подписка», как прежде
            elif t.what == "access_stopped":
                events.emit(ev.evt_subscription_expired, "", fields, to=[to], actions=[])
            else:                                       # access_back
                events.emit(ev.evt_subscription_extended, _ends(c), {**fields, "at": timeutil.now_iso()}, to=[to])
        else:
            if c is None or not c.tg_id or not owner:
                continue
            to = eventto.user(services, c)
            if to is None:
                continue
            if t.what in _RESUMED:
                fields = {"profile": profile, "at": timeutil.now_iso(), "days": int(t.days or 0)}
                if t.what == "pause_auto_ended" and t.end is not None:
                    fields["end"] = str(t.end)
                # без «💳 Подписка»: кнопку несёт только «снята администратором»
                events.emit(ev.evt_subscription_resumed, _RESUMED[t.what], fields, to=[to], actions=[])
            elif t.what == "extended":
                fields = {"profile": profile, "at": timeutil.now_iso(), **_credit_fields(t.credit)}
                if t.end is not None:
                    fields["end"] = str(t.end)
                events.emit(ev.evt_subscription_extended, "forever" if t.end is None else "dated", fields, to=[to])
            elif t.what == "expired":
                events.emit(ev.evt_subscription_expired, "", {"profile": profile}, to=[to],
                            actions=["open:subscription"])
            elif t.what == "expiring":
                fields = {"profile": profile, "left": int(t.minutes or 0) * 60,
                          "label": _label(t.minutes or 0, t.threshold)}
                if t.grace_offer:
                    fields["grace_days"] = settings.get_int("grace.grace_days", 14)
                    events.emit(ev.evt_subscription_expires_soon, "grace_offer", fields, to=[to])
                else:
                    events.emit(ev.evt_subscription_expires_soon, "plain", fields, to=[to],
                                actions=["open:subscription"])
    return []
