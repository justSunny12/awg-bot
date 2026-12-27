"""subscription.py — тексты событий подписки: срок истекает и истёк, продление
и счёт дней приостановки, приостановка и её снятие, взятая отсрочка.

Слова те же, что у прежних функций текста (`domain/notices/traffic`,
`domain/notices/subscription`, `domain/services/subscription/notes`,
`bot/texts/admin/notices`, `bot/texts/client/activation`): там они теперь
берутся отсюда. Подписи порогов «сколько осталось» задаёт настройка: событие
несёт подпись достигнутого порога готовой, без неё — остаток словами.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render import moment
from awgbot.render.events import Shown, template
from awgbot.render.profile import friend_blocked_text, friend_unblocked_text
from awgbot.render.panel.client import RENEW
from awgbot.render.units import plural_ru
from awgbot.render.words import at_of, days, esc, esc_q, link, name_of, num, text, when, when_or_none

# Тексты уведомлений (сухие, без слов про оплату).
TXT_EXPIRED_CLIENT = "🔴 Подписка истекла — доступ приостановлен"
TXT_EXPIRING_CLIENT = "🟡 Подписка истекает через {label}"
# с кнопкой отсрочки: строка объясняет, что делает кнопка под ней
TXT_EXPIRING_CLIENT_GRACE = "🟡 Подписка истекает через {label} — можно взять отсрочку на {days}"
TXT_EXPIRING_ADMIN = "⏳ Профиль {name}: подписка истекает через {label}"     # name — ссылка
TXT_EXPIRED_ADMIN = "🔴 Профиль {name}: подписка истекла — доступ приостановлен"

TXT_EXTENDED = "✅ Подписка продлена до {end}"
TXT_EXTENDED_FOREVER = "Подписка теперь бессрочная 🎉"


def left_label(mins_left: int) -> str:
    """«3 дня» / «5 часов» / «меньше часа» — остаток словами для уведомления
    о сроке, когда ближайший порог уже позади."""
    days_, hours = -(-mins_left // 1440), -(-mins_left // 60)      # вверх, как left_brief
    if mins_left >= 1440:
        return f"{days_} {plural_ru(days_, 'день', 'дня', 'дней')}"
    if hours >= 1:
        return f"{hours} {plural_ru(hours, 'час', 'часа', 'часов')}"
    return "меньше часа"


def extended_text(end: str | None, credit: str) -> str:
    """Продление: до какой даты (`end` — словами; `None` — бессрочная) и что стало
    со счётом приостановки (`credit` — строка или пусто)."""
    msg = TXT_EXTENDED_FOREVER if end is None else TXT_EXTENDED.format(end=end)
    if credit:
        msg += f".\n{credit}" if not msg.endswith(".") else f"\n{credit}"
    return msg


# ── счёт дней приостановки ───────────────────────────────────────────────────

def pause_kind_ru(kind: str) -> str:
    return "годовой" if kind == "year" else "ежемесячной"


def credit_line(kind: str, reason: str, before: int, after: int, cap: int, full: int) -> str:
    """Что стало со счётом дней паузы при оплате периода `kind`; `full` — сколько
    начисляется за период этого вида (настройка)."""
    if kind not in ("year", "month"):
        return ""
    if reason == "expired":
        return ("⏸️ Дни паузы за этот период не начислены: подписка продлена после истечения. "
                f"Доступно {days(after)}")
    if reason == "grace":
        return ("⏸️ Дни паузы за этот период не начислены: в прошлом периоде использована "
                f"отсрочка. Доступно {days(after)}")
    if reason == "cap":
        return f"⏸️ Дни паузы не добавлены: на счёте уже не меньше максимума {pause_kind_ru(kind)} подписки ({cap})"
    added = after - before
    partial = added < full
    note = ("" if not partial
            else " (максимум)" if kind == "year"
            else " (максимум для ежемесячной подписки)")
    return f"⏸️ Дней паузы +{added} → {after}{note}"


# ── приостановка ─────────────────────────────────────────────────────────────

def pause_auto_ended_client(actual_days: int, end: str) -> str:
    """end — дата окончания подписки словами."""
    return (f"▶️ Пауза завершена автоматически (истёк максимальный срок). "
            f"Учтено {actual_days} дн. паузы, подписка активна до "
            f"{end}")


def pause_friend_started(device_name: str) -> str:
    return (f"⏸️ Доступ к устройству «{esc(device_name)}» приостановлен владельцем "
            "(подписка на паузе)")


def pause_friend_ended(device_name: str) -> str:
    return f"▶️ Доступ к устройству «{esc(device_name)}» снова активен"


def pause_by_code_client(actual_days: int) -> str:
    return f"▶️ Пауза снята по коду из письма. Использовано {actual_days} дн."


def pause_lifted_notice(end: str | None) -> str:
    """«▶️ Пауза снята администратором — подписка до 15.09.27»; end — дата словами."""
    sub = f"подписка до {end}" if end else "подписка бессрочная"
    return f"▶️ Пауза снята администратором — {sub}"


def grace_activated_admin(link_: str, days_: int) -> str:
    """link_ — имя профиля ссылкой (готовая разметка)."""
    return f"🙏 Профиль {link_}: взята отсрочка на {days_} дн."


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _profile(s: Shown) -> str:
    """Имя профиля ссылкой на его карточку (экранирование прежних текстов домена)."""
    return link("profile", s.fields["profile"], esc(name_of(s.fields["profile"])))


def _label(s: Shown) -> str:
    """Подпись достигнутого порога из настройки; без неё — остаток словами. Пустая подпись — тоже «без неё»: её шлёт
    такт, когда порог проспан или подписи у порога нет."""
    label = s.get("label")
    return esc(str(label)) if label else left_label(num(s, "left") // 60)


def _device(s: Shown) -> str:
    return name_of(s.fields["device"])


def _end(s: Shown) -> str | None:
    end = when_or_none(s, "end")
    return None if end is None else moment.fmt_end_ui(end, s.tz, at_of(s))


def period_changed_notice(end: str | None) -> str:
    """«Срок подписки изменён: до 15.10.27» / «… бессрочно»; end — дата окончания словами."""
    return "Срок подписки изменён: " + (f"до {end}" if end else "подписка бессрочная")



@template(ev.evt_subscription_expired, roles=["user"])
def _expired_owner(s: Shown) -> str:
    # продлевает только администратор: без второй строки пользователь ищет кнопку оплаты, которой нет
    return f"{TXT_EXPIRED_CLIENT}\n{RENEW}"


@template(ev.evt_subscription_expired, roles=["holder"])
def _expired_holder(s: Shown) -> str:
    # имя владельца — текстом: ссылка на карточку профиля открывается только у администратора
    return friend_blocked_text(_device(s), esc(name_of(s.fields["profile"])))


@template(ev.evt_subscription_expired, roles=["admin"])
def _expired_admin(s: Shown) -> str:
    return TXT_EXPIRED_ADMIN.format(name=_profile(s))


@template(ev.evt_subscription_expires_soon, variants=["plain"], roles=["user"])
def _expiring_owner(s: Shown) -> str:
    return TXT_EXPIRING_CLIENT.format(label=_label(s))


@template(ev.evt_subscription_expires_soon, variants=["grace_offer"], roles=["user"])
def _expiring_owner_grace(s: Shown) -> str:
    return TXT_EXPIRING_CLIENT_GRACE.format(label=_label(s), days=days(num(s, "grace_days")))


@template(ev.evt_subscription_expires_soon, variants=["plain"], roles=["admin"])
def _expiring_admin(s: Shown) -> str:
    return TXT_EXPIRING_ADMIN.format(name=_profile(s), label=_label(s))


def _credit(s: Shown) -> str:
    return credit_line(text(s, "credit_kind"), text(s, "credit_reason"), num(s, "credit_before"),
                       num(s, "credit_after"), num(s, "credit_cap"), num(s, "credit_full"))


@template(ev.evt_subscription_extended, variants=["dated"], roles=["user"])
def _extended_dated(s: Shown) -> str:
    return extended_text(moment.fmt_end_ui(when(s, "end"), s.tz, at_of(s)), _credit(s))


@template(ev.evt_subscription_extended, variants=["forever"], roles=["user"])
def _extended_forever(s: Shown) -> str:
    return extended_text(None, _credit(s))


@template(ev.evt_subscription_extended, roles=["holder"])
def _extended_holder(s: Shown) -> str:
    return friend_unblocked_text(_device(s))


@template(ev.evt_subscription_paused, roles=["holder"])
def _paused_holder(s: Shown) -> str:
    return pause_friend_started(_device(s))


@template(ev.evt_subscription_resumed, roles=["holder"])
def _resumed_holder(s: Shown) -> str:
    return pause_friend_ended(_device(s))


@template(ev.evt_subscription_resumed, variants=["auto"], roles=["user"])
def _resumed_auto(s: Shown) -> str:
    return pause_auto_ended_client(num(s, "days"), moment.fmt_end_ui(when(s, "end"), s.tz, at_of(s)))


@template(ev.evt_subscription_resumed, variants=["email_code"], roles=["user"])
def _resumed_by_code(s: Shown) -> str:
    return pause_by_code_client(num(s, "days"))


@template(ev.evt_subscription_resumed, variants=["by_admin"], roles=["user"])
def _resumed_by_admin(s: Shown) -> str:
    return pause_lifted_notice(_end(s))


@template(ev.evt_subscription_grace_taken)
def _grace_taken(s: Shown) -> str:
    return grace_activated_admin(link("profile", s.fields["profile"], esc_q(name_of(s.fields["profile"]))),
                                 num(s, "days"))


@template(ev.evt_subscription_period_changed)
def _period(s: Shown) -> str:
    end = when_or_none(s, "end")
    return period_changed_notice(None if end is None else moment.fmt_end_ui(end, s.tz, at_of(s)))
