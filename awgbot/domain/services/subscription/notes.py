"""notes.py — факты модуля подписок («кому и о чём») в события и прежние уведомления.

Модуль агента говорит только, кому и о чём: владельцу, держателю устройства,
администратору. Истечение, приближение срока, продление и приостановка — событиями
(адресат — участник профиля или держателя; у кого аккаунта Telegram нет, тому и
прежде не писали); снятие приостановки — прежними уведомлениями (текст, адресат —
Telegram-аккаунт профиля или держателя).
"""
from __future__ import annotations

from awgbot.common import config, settings
from awgbot.proto import events as ev
from awgbot.util import timeutil
from awgbot.render import subscription as _render
from awgbot.domain.services import eventto
from awgbot.domain.services.types import Notification, PauseCredit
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


# факт модуля → событие каталога: один факт разным адресатам — одно событие
_KIND = {
    "extended": ev.evt_subscription_extended, "access_back": ev.evt_subscription_extended,
    "expired": ev.evt_subscription_expired, "access_stopped": ev.evt_subscription_expired,
    "expiring": ev.evt_subscription_expires_soon,
    "pause_started": ev.evt_subscription_paused,
    "pause_ended": ev.evt_subscription_resumed, "pause_auto_ended": ev.evt_subscription_resumed,
    "pause_ended_by_code": ev.evt_subscription_resumed,
}


def _variant(t) -> str:
    """Вариант события по факту: как снята приостановка."""
    return {"pause_auto_ended": "auto", "pause_ended_by_code": "email_code"}.get(t.what, "")


def _ends(c) -> str:
    """Вариант продления по подписке профиля: бессрочная или до даты (держателю слова одни)."""
    return "forever" if c is not None and not getattr(c, "effective_period_end", None) else "dated"


def notes(services, tells, *, owner: bool = True) -> list[Notification]:
    """События по фактам — в их порядке; в ответе — прежние уведомления о снятии
    приостановки. `owner=False` — владельцу не говорить (на экране правки условий
    администратор выключил «уведомить»): держателям и администратору — как всегда."""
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
    out: list[Notification] = []
    for t in tells:
        kind, variant = _KIND[t.what], _variant(t)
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
            if t.what == "pause_ended":
                out.append(Notification(d.friend_tg_id, _pause_friend_ended(d.name), kind=kind, variant=variant))
                continue
            # у кого аккаунта Telegram нет — тому и прежде не писали
            to = eventto.holder(services, d)
            if to is None:
                continue
            fields = {"profile": profile, "device": eventto.ref(d)}
            if t.what == "pause_started":
                events.emit(ev.evt_subscription_paused, "", fields, to=[to])
            elif t.what == "access_stopped":
                events.emit(ev.evt_subscription_expired, "", fields, to=[to], actions=[])
            else:                                       # access_back
                events.emit(ev.evt_subscription_extended, _ends(c), {**fields, "at": timeutil.now_iso()}, to=[to])
        else:
            if c is None or not c.tg_id or not owner:
                continue
            if t.what == "pause_auto_ended":
                out.append(Notification(c.tg_id, _pause_auto_ended_client(t.days, end_of(t.end)), kind=kind,
                                        variant=variant))
                continue
            if t.what == "pause_ended_by_code":
                out.append(Notification(c.tg_id, _pause_by_code_client(t.days), kind=kind, variant=variant))
                continue
            to = eventto.user(services, c)
            if to is None:
                continue
            if t.what == "extended":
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
    return out
