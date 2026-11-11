"""notes.py — факты модуля подписок («кому и о чём») в прежние уведомления.

Модуль агента говорит только, кому и о чём: владельцу, держателю устройства,
администратору. Здесь — прежние тексты и признаки (`action`,
`grace_offer_client_id`), адресат — Telegram-аккаунт профиля или держателя;
у кого аккаунта нет, тому и прежде не писали.
"""
from __future__ import annotations

from awgbot.common import config, settings
from awgbot.proto import events as ev
from awgbot.util import timeutil
from awgbot.util.textfmt import _days
from awgbot.domain.services.base import _e
from awgbot.domain.services.types import Notification, PauseCredit
from awgbot.domain.services.blocks import _friend_blocked_text, _friend_unblocked_text
from awgbot.domain.notices.subscription import pause_credit_line
from awgbot.domain.notices.traffic import (_TXT_EXPIRED_ADMIN, _TXT_EXPIRED_CLIENT, _TXT_EXPIRING_ADMIN,
                                            _TXT_EXPIRING_CLIENT, _TXT_EXPIRING_CLIENT_GRACE, _left_label)


_TXT_EXTENDED = "✅ Подписка продлена до {end}"
_TXT_EXTENDED_FOREVER = "Подписка теперь бессрочная 🎉"


# ── Тексты приостановки подписки ─────────────────────────────────────────────

def _pause_auto_ended_client(actual_days: int, new_end) -> str:
    return (f"▶️ Пауза завершена автоматически (истёк максимальный срок). "
            f"Учтено {actual_days} дн. паузы, подписка активна до "
            f"{timeutil.fmt_end_ui(new_end)}")


def _pause_friend_started(device_name: str) -> str:
    return (f"⏸️ Доступ к устройству «{_e(device_name)}» приостановлен владельцем "
            "(подписка на паузе)")


def _pause_friend_ended(device_name: str) -> str:
    return f"▶️ Доступ к устройству «{_e(device_name)}» снова активен"


def _pause_by_code_client(actual_days: int) -> str:
    return f"▶️ Пауза снята по коду из письма. Использовано {actual_days} дн."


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
    msg = _TXT_EXTENDED_FOREVER if end is None else _TXT_EXTENDED.format(end=timeutil.fmt_end_ui(end))
    line = pause_credit_line(credit_of(t.credit))      # что стало со счётом приостановки
    if line:
        msg += f".\n{line}" if not msg.endswith(".") else f"\n{line}"
    return msg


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
    """Вариант события по факту: чем продлена, предложена ли отсрочка, как снята приостановка."""
    if t.what == "extended" and t.to == "owner":
        return "forever" if t.end is None else "dated"
    if t.what == "expiring":
        return "grace_offer" if t.grace_offer else "plain"
    return {"pause_auto_ended": "auto", "pause_ended_by_code": "email_code"}.get(t.what, "")


def notes(services, tells) -> list[Notification]:
    """Уведомления по фактам — в их порядке."""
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

    out: list[Notification] = []
    for t in tells:
        kind, variant = _KIND[t.what], _variant(t)
        c = client(t.profile)
        if t.to == "admin":
            link = services.cl_link(c)
            text = (_TXT_EXPIRED_ADMIN.format(name=link) if t.what == "expired"
                    else _TXT_EXPIRING_ADMIN.format(name=link, label=_label(t.minutes or 0, t.threshold)))
            out.append(Notification(config.ADMIN_ID, text, action=("extend", int(t.profile)), kind=kind, variant=variant))
        elif t.to == "holder":
            d = device(t.device) if t.device is not None else None
            if d is None or not d.friend_tg_id:
                continue
            if t.what == "access_stopped":
                text = _friend_blocked_text(d.name, services.cl_link(c))
            elif t.what == "access_back":
                text = _friend_unblocked_text(d.name)
            elif t.what == "pause_started":
                text = _pause_friend_started(d.name)
            else:
                text = _pause_friend_ended(d.name)
            out.append(Notification(d.friend_tg_id, text, kind=kind, variant=variant))
        else:
            if c is None or not c.tg_id:
                continue
            if t.what == "extended":
                out.append(Notification(c.tg_id, _extended(t), kind=kind, variant=variant))
            elif t.what == "expired":
                out.append(Notification(c.tg_id, _TXT_EXPIRED_CLIENT, action=("sub", 0), kind=kind, variant=variant))
            elif t.what == "expiring":
                label = _label(t.minutes or 0, t.threshold)
                text = (_TXT_EXPIRING_CLIENT_GRACE.format(label=label, days=_days(settings.get_int("grace.grace_days", 14)))
                        if t.grace_offer else _TXT_EXPIRING_CLIENT.format(label=label))
                out.append(Notification(c.tg_id, text, grace_offer_client_id=int(t.profile) if t.grace_offer else 0,
                                        action=("sub", 0), kind=kind, variant=variant))
            elif t.what == "pause_auto_ended":
                out.append(Notification(c.tg_id, _pause_auto_ended_client(t.days, end_of(t.end)), kind=kind, variant=variant))
            elif t.what == "pause_ended_by_code":
                out.append(Notification(c.tg_id, _pause_by_code_client(t.days), kind=kind, variant=variant))
    return out
