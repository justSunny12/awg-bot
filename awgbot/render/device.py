"""device.py — тексты событий устройств: добавлено администратором, передано,
перенесено в другой профиль, удалено.

Слова те же, что у прежних функций текста (`bot/texts/admin/notices`,
`bot/texts/client/friends`): там они теперь берутся отсюда. Имя человека —
ссылкой на его Telegram, имя устройства — текстом в кавычках-ёлочках.

Первое устройство администратора после установки — два сообщения: пояснение
(событие и его шаблон) и конфиг VPN; конфиг — секрет, событием не едет и уходит
прямой отправкой интерфейса.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.profile import account_link, n_devices
from awgbot.render.units import plural_ru
from awgbot.render.words import esc_q, name_of, num, text


def slots_phrase(count: int, limit: int) -> str:
    """«Теперь у тебя 1 из 1 устройства» — родительный падеж от лимита."""
    if not limit:
        return f"Теперь у тебя {n_devices(count)}"
    word = plural_ru(limit, "устройства", "устройств", "устройств")
    return f"Теперь у тебя {count} из {limit} {word}"


def reassign_donor_notice(name: str, count: int, limit: int) -> str:
    return f"Администратор перенёс устройство «{esc_q(name)}» из твоего профиля в другой.\n" + slots_phrase(count, limit)


def reassign_recipient_notice(name: str, count: int, limit: int, *,
                              recipient_is_admin: bool = False) -> str:
    head = (f"Устройство «{esc_q(name)}» добавлено в твой профиль." if recipient_is_admin
            else f"Администратор добавил в твой профиль устройство «{esc_q(name)}».")
    return head + "\n" + slots_phrase(count, limit)


def reassign_recipient_notice_with_slot(name: str, count: int, limit: int, *,
                                        recipient_is_admin: bool = False) -> str:
    if recipient_is_admin:
        head = f"Устройство «{esc_q(name)}» добавлено в твой профиль, лимит устройств увеличен."
    else:
        head = f"Администратор добавил в твой профиль устройство «{esc_q(name)}» и увеличил лимит устройств."
    return head + "\n" + slots_phrase(count, limit)


def lent_device_deleted_by_holder_notice(who: str, name: str, used: int, limit: int) -> str:
    """Владельцу: держатель удалил переданное устройство; второй строкой —
    сколько ещё можно добавить (без лимита или без места — строки нет). who —
    имя держателя ссылкой на его Telegram (готовая разметка)."""
    head = (f"🗑 Профиль {who} удалил у себя устройство «{esc_q(name)}», "
            "которое ты ему передал")
    free = limit - used
    if not limit or free <= 0:
        return head
    return f"{head}.\nМесто освободилось: можно добавить ещё {free}"


def lent_device_deleted_by_admin_notice(name: str) -> str:
    return (f"🗑 Администратор удалил устройство «{esc_q(name)}», которым ты пользовался, — "
            "VPN на нём больше не работает")


def lent_device_reassigned_notice(name: str) -> str:
    return (f"🔀 Устройство «{esc_q(name)}», которым ты пользовался, администратор перенёс "
            "в другой профиль — VPN на нём у тебя больше не работает")


def lent_device_deleted_by_owner_notice(who: str, name: str) -> str:
    """who — имя владельца ссылкой на его Telegram (готовая разметка)."""
    return (f"🗑 Профиль {who} удалил устройство «{esc_q(name)}», "
            "которым ты пользовался, — VPN на нём больше не работает")


def friend_activated_host_notice(device_name: str, who: str) -> str:
    """Владельцу: who — имя принявшего ссылкой на его Telegram (готовая разметка)."""
    return f"👤 Профиль {who} принял приглашение — устройство «{esc_q(device_name)}» теперь у него"


def admin_bootstrap(address: str) -> str:
    """Первое устройство администратора, заведённое ботом самостоятельно: пояснение
    (конфиг — следующим сообщением)."""
    return ("🔑 Завёл тебе первое устройство «Админ» (<code>" + esc_q(address) + "</code>).\n\n"
            "Устройства, добавленные не ботом, попадают в карантин и поднимают "
            "тревогу — значит взять себе доступ «снаружи» больше нельзя, и первое "
            "устройство бот обязан выдать сам. Ссылка ниже: импортируй её в "
            "AmneziaVPN.\n\n"
            "QR и файл — в меню, карточка устройства")


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _device(s: Shown) -> str:
    return name_of(s.fields["device"])


@template(ev.evt_device_added, variants=["by_admin"])
def _added_by_admin(s: Shown) -> str:
    return reassign_recipient_notice(_device(s), num(s, "used"), num(s, "limit"))


@template(ev.evt_device_handed_over)
def _handed_over(s: Shown) -> str:
    return friend_activated_host_notice(_device(s), account_link("participant_tg", s.fields["holder"]))


# получатель-администратор (перенос в свой профиль) читает «добавлено», без «Администратор добавил»
@template(ev.evt_device_reassigned, variants=["to"], roles=["user"])
def _to_user(s: Shown) -> str:
    return reassign_recipient_notice(_device(s), num(s, "used"), num(s, "limit"))


@template(ev.evt_device_reassigned, variants=["to"], roles=["admin"])
def _to_admin(s: Shown) -> str:
    return reassign_recipient_notice(_device(s), num(s, "used"), num(s, "limit"), recipient_is_admin=True)


@template(ev.evt_device_reassigned, variants=["to_with_slot"], roles=["user"])
def _to_slot_user(s: Shown) -> str:
    return reassign_recipient_notice_with_slot(_device(s), num(s, "used"), num(s, "limit"))


@template(ev.evt_device_reassigned, variants=["to_with_slot"], roles=["admin"])
def _to_slot_admin(s: Shown) -> str:
    return reassign_recipient_notice_with_slot(_device(s), num(s, "used"), num(s, "limit"), recipient_is_admin=True)


@template(ev.evt_device_reassigned, variants=["from"], roles=["user", "admin"])
def _from(s: Shown) -> str:
    return reassign_donor_notice(_device(s), num(s, "used"), num(s, "limit"))


@template(ev.evt_device_reassigned, variants=["holder"], roles=["holder"])
def _lent_reassigned(s: Shown) -> str:
    return lent_device_reassigned_notice(_device(s))


@template(ev.evt_device_removed, variants=["by_holder"], roles=["user"])
def _removed_by_holder(s: Shown) -> str:
    return lent_device_deleted_by_holder_notice(account_link("profile_tg", s.fields["holder"]), _device(s),
                                                num(s, "used"), num(s, "limit"))


@template(ev.evt_device_removed, variants=["by_admin", "profile_deleted"], roles=["holder"])
def _removed_by_admin(s: Shown) -> str:
    return lent_device_deleted_by_admin_notice(_device(s))


@template(ev.evt_device_removed, variants=["by_owner"], roles=["holder"])
def _removed_by_owner(s: Shown) -> str:
    return lent_device_deleted_by_owner_notice(account_link("profile_tg", s.fields["owner"]), _device(s))


@template(ev.evt_device_admin_bootstrap)
def _admin_bootstrap(s: Shown) -> str:
    return admin_bootstrap(text(s, "address"))
