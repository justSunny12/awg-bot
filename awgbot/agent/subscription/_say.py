"""_say.py — кому и о чём говорит модуль подписок: факты действия («кому и о чём») —
событиями в очередь, после записи действия.

Адресат — участник профиля или держателя устройства; у кого аккаунта в чате нет, тому
и прежде не писали. Администратору — по умолчанию. Слова — шаблоны интерфейса: здесь только
имя события, вариант и поля.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from awgbot.agent.access.model import ProfileId
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.subscription.model import Credit, Tell
from awgbot.common import config
from awgbot.proto import events as ev
from awgbot.proto.eventq import To
from awgbot.proto.types import Moment
from awgbot.render import subscription as words
from awgbot.render import timeutil

if TYPE_CHECKING:
    from awgbot.agent.subscription.ops import Subscription

# как снята приостановка — вариант события держателю о снятии: владельцу его называет сам факт,
# держателю («доступ снова активен») — вызывающий (`how`): факт модуля у всех путей один
HOW = ("auto", "email_code", "by_admin", "by_owner")


def _label(minutes: int, threshold: int | None) -> str:
    """Сколько осталось — подписью достигнутого порога, если ровно на нём; проспали
    порог (осталось меньше) — словами по остатку."""
    if threshold is not None and int(minutes) >= int(threshold):
        for th, label in config.NOTIFY_THRESHOLDS_MINUTES:
            if int(th) == int(threshold):
                return str(label)
    return words.left_label(int(minutes))


def _credit_fields(s: "Subscription", c: Credit | None) -> dict[str, object]:
    """Счёт приостановки после оплаты — полями события; полный размер начисления —
    той же настройкой и при тех же условиях, что у строки счёта на экране."""
    if c is None or c.kind not in ("year", "month"):
        return {}
    conf = s.conf()
    full = 0 if c.reason in ("expired", "grace", "cap") else (
        conf.pause_year_days if c.kind == "year" else conf.pause_month_days)
    return {"credit_kind": str(c.kind), "credit_reason": str(c.reason), "credit_before": int(c.before),
            "credit_after": int(c.after), "credit_cap": int(c.cap), "credit_full": int(full)}


def _forever(s: "Subscription", profile: ProfileId) -> bool:
    """Подписка профиля бессрочная сейчас (держателю продление говорится одними словами)."""
    st = s.store.state(profile)
    return st is not None and not st.effective_end


def say(s: "Subscription", tells: Iterable[Tell], *, owner: bool = True, how: str = "") -> None:
    """События по фактам — в их порядке. `owner=False` — владельцу не говорить (на экране
    правки условий администратор выключил «уведомить»): держателям и администратору — как
    всегда. `how` — как снята приостановка (`HOW`): вариант события держателю о снятии; у
    действия без снятия приостановки — пусто. Сборка без очереди и людей не говорит."""
    events, people = s.events, s.people
    if events is None or people is None:
        return
    for t in tells:
        profile = people.ref(t.profile)
        if t.to == "admin":
            if t.what == "expired":
                events.emit(ev.evt_subscription_expired, "", {"profile": profile}, actions=["do:extend"])
            else:
                events.emit(ev.evt_subscription_expires_soon, "plain",
                            {"profile": profile, "left": int(t.minutes or 0) * 60,
                             "label": _label(t.minutes or 0, t.threshold)}, actions=["do:extend"])
        elif t.to == "holder":
            dev = people.device(t.device) if t.device is not None else None
            if dev is None or dev.holder is None:
                continue
            to = people.to(dev.holder, "holder")
            if to is None:
                continue
            fields: dict[str, object] = {"profile": profile, "device": {"id": int(dev.id), "name": str(dev.name)}}
            if t.what == "pause_started":
                events.emit(ev.evt_subscription_paused, "", fields, to=[to])
            elif t.what == "pause_ended":
                _resumed_holder(events, how, {**fields, "at": timeutil.now_iso()}, to)
            elif t.what == "access_stopped":
                events.emit(ev.evt_subscription_expired, "", fields, to=[to], actions=[])
            elif _forever(s, t.profile):                # access_back
                events.emit(ev.evt_subscription_extended, "forever", {**fields, "at": timeutil.now_iso()}, to=[to])
            else:
                events.emit(ev.evt_subscription_extended, "dated", {**fields, "at": timeutil.now_iso()}, to=[to])
        else:
            if not owner:
                continue
            to = people.to(t.profile, "user")
            if to is None:
                continue
            if t.what == "pause_auto_ended":
                fields = {"profile": profile, "at": timeutil.now_iso(), "days": int(t.days or 0)}
                if t.end is not None:
                    fields["end"] = str(t.end)
                # без «💳 Подписка»: кнопку несёт только «снята администратором»
                events.emit(ev.evt_subscription_resumed, "auto", fields, to=[to], actions=[])
            elif t.what == "pause_ended_by_code":
                fields = {"profile": profile, "at": timeutil.now_iso(), "days": int(t.days or 0)}
                events.emit(ev.evt_subscription_resumed, "email_code", fields, to=[to], actions=[])
            elif t.what == "extended":
                fields = {"profile": profile, "at": timeutil.now_iso(), **_credit_fields(s, t.credit)}
                if t.end is None:
                    events.emit(ev.evt_subscription_extended, "forever", fields, to=[to])
                else:
                    fields["end"] = str(t.end)
                    events.emit(ev.evt_subscription_extended, "dated", fields, to=[to])
            elif t.what == "expired":
                events.emit(ev.evt_subscription_expired, "", {"profile": profile}, to=[to],
                            actions=["open:subscription"])
            elif t.what == "expiring":
                fields = {"profile": profile, "left": int(t.minutes or 0) * 60,
                          "label": _label(t.minutes or 0, t.threshold)}
                if t.grace_offer:
                    fields["grace_days"] = s.conf().grace_days
                    events.emit(ev.evt_subscription_expires_soon, "grace_offer", fields, to=[to])
                else:
                    events.emit(ev.evt_subscription_expires_soon, "plain", fields, to=[to],
                                actions=["open:subscription"])


def _resumed_holder(events: Emitter, how: str, fields: dict[str, object], to: To) -> None:
    """Держателю — «доступ снова активен» вариантом способа снятия, без «💳 Подписка»."""
    if how == "auto":
        events.emit(ev.evt_subscription_resumed, "auto", fields, to=[to], actions=[])
    elif how == "email_code":
        events.emit(ev.evt_subscription_resumed, "email_code", fields, to=[to], actions=[])
    elif how == "by_admin":
        events.emit(ev.evt_subscription_resumed, "by_admin", fields, to=[to], actions=[])
    elif how == "by_owner":
        events.emit(ev.evt_subscription_resumed, "by_owner", fields, to=[to], actions=[])
    else:
        raise ValueError(f"снятие приостановки без способа снятия ({how!r})")


def period_changed(s: "Subscription", profile: ProfileId, end: Moment | None) -> None:
    """«Срок подписки изменён» владельцу (у кого аккаунта в чате нет — тому и прежде не писали)."""
    events, people = s.events, s.people
    if events is None or people is None:
        return
    to = people.to(profile, "user")
    if to is None:
        return
    fields: dict[str, object] = {"profile": people.ref(profile), "at": timeutil.now_iso()}
    if end:
        fields["end"] = str(end)
    events.emit(ev.evt_profile_terms_changed, "period", fields, to=[to])


def lifted_by_admin(s: "Subscription", profile: ProfileId, end: Moment | None) -> None:
    """«Пауза снята администратором» владельцу, с новым концом подписки."""
    events, people = s.events, s.people
    if events is None or people is None:
        return
    to = people.to(profile, "user")
    if to is None:
        return
    fields: dict[str, object] = {"profile": people.ref(profile), "at": timeutil.now_iso()}
    if end:
        fields["end"] = str(end)
    events.emit(ev.evt_subscription_resumed, "by_admin", fields, to=[to])
