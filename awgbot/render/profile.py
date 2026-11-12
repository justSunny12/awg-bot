"""profile.py — тексты событий профиля: ручные блокировки и их снятие, правка
условий администратором, активация приглашения и гость, ставший пользователем.

Слова те же, что у прежних функций текста (`domain/services/blocks`,
`bot/texts/admin/notices`, `bot/texts/client/activation`, `bot/texts/client/friends`):
там они теперь берутся отсюда. Слова держателю о доступе к устройству общие с
событиями подписки — они здесь же.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render import moment
from awgbot.render.events import Shown, template
from awgbot.render.units import _BYTES_PER_GB, amount, plural_ru
from awgbot.render.words import at_of, esc, esc_q, items, link, name_of, num, when_or_none

ACTIVATION_OK = "🎉 Доступ открыт"


# ── держателю: доступ к устройству ───────────────────────────────────────────

def friend_blocked_text(device_name: str, owner_link: str = "") -> str:
    """Держателю: подписка владельца кончилась. owner_link — имя владельца
    готовой разметкой (ссылка на профиль); без него — «у владельца»."""
    who = f"у профиля {owner_link}" if owner_link else "у владельца доступа"
    return f"🔴 Доступ к устройству «{esc(device_name)}» приостановлен: {who} закончилась подписка"


def friend_unblocked_text(device_name: str) -> str:
    return f"🟢 Доступ к устройству «{esc(device_name)}» снова активен"


# Держателю при РУЧНОЙ блокировке — кто и что: не «закончилась подписка»
def friend_manual_blocked_text(device_name: str, by_admin: bool = False) -> str:
    who = "администратором" if by_admin else "владельцем"
    return f"🔒 Доступ к устройству «{esc(device_name)}» приостановлен {who}"


def friend_manual_unblocked_text(device_name: str) -> str:
    return f"🔓 Доступ к устройству «{esc(device_name)}» восстановлен"


# ── владельцу: ручные блокировки ─────────────────────────────────────────────

def manual_device_blocked_client(name: str, by_admin: bool = False) -> str:
    """Владельцу: кто заблокировал — из карточки через неделю не узнать."""
    return f"🔒 Устройство «{esc(name)}» заблокировано" + (" администратором" if by_admin else "")


def manual_device_unblocked_client(name: str) -> str:
    return f"🔓 Устройство «{esc(name)}» разблокировано"


# Владельцу — кто из держателей заблокировал его переданное устройство:
# «владелец» у устройства один, а блок своей кнопкой на переданном ставит держатель.
# who — имя держателя ссылкой на его Telegram (готовая разметка).
def holder_blocked_owner_text(who: str, device_name: str) -> str:
    return f"🔒 Профиль {who} заблокировал устройство «{esc(device_name)}»"


def holder_unblocked_owner_text(who: str, device_name: str) -> str:
    return f"🔓 Профиль {who} разблокировал устройство «{esc(device_name)}»"


# Пользователю сообщаем о его же блокировке — имя не подставляем (адресат и есть
# субъект), поэтому текст без параметров.
def manual_client_blocked() -> str:
    return "🔒 Твой доступ приостановлен администратором"


def manual_client_unblocked() -> str:
    return "🔓 Твой доступ восстановлен"


# ── правка условий администратором ───────────────────────────────────────────

def limit_changed_notice(old: int, new: int) -> str:
    def _fmt(v: int) -> str:
        return "∞" if v == 0 else str(v)
    return f"Лимит устройств изменён: {_fmt(old)} → {_fmt(new)}"


def traffic_limit_changed_notice(old_b: int, new_b: int) -> str:
    """«Лимит трафика изменён: ∞ → 100 ГБ в месяц»."""
    def _f(b: int) -> str:
        return amount(b, _BYTES_PER_GB) if b else "∞"
    tail = " ГБ в месяц" if new_b else " в месяц"
    return f"Лимит трафика изменён: {_f(old_b)} → {_f(new_b)}{tail}"


def period_changed_notice(end: str | None) -> str:
    """«Срок подписки изменён: до 15.10.27» / «… бессрочно»; end — дата окончания словами."""
    return "Срок подписки изменён: " + (f"до {end}" if end else "подписка бессрочная")


# ── активация и гость, ставший пользователем ─────────────────────────────────

def activated_admin_notice(name: str, who: str) -> str:
    """«🎉 [Ксюша]: доступ активирован (@handle)»; name — готовая разметка."""
    return f"🎉 {name}: доступ активирован ({esc_q(who)})"


def guest_upgraded_admin_tail(donor: str, moved: int, limit: int) -> str:
    """Хвост уведомления админу: «(от профиля [Вася])»; donor — готовая разметка."""
    return (f"\nПеренесено переданных устройств: {moved} "
            f"(от профиля {donor}), "
            f"лимит подписки {limit if limit else 'без ограничения'}")


def n_devices(n: int) -> str:
    return f"{n} {plural_ru(n, 'устройство', 'устройства', 'устройств')}"


def names_list(names: list[str]) -> str:
    q = [f"«{esc_q(n)}»" for n in names]
    if len(q) <= 1:
        return "".join(q)
    return ", ".join(q[:-1]) + " и " + q[-1]


def guest_upgraded_donor_notice(names: list[str], holder: str, used: int, limit: int) -> str:
    """Дарителю: гость стал пользователем, переданное ушло к нему. Хвост — как у
    «удалил у себя»: «Место освободилось: можно добавить ещё N»; места нет —
    «У тебя теперь 3 из 3 устройств», без лимита — «У тебя теперь 2 устройства».
    holder — имя ссылкой на его Telegram (готовая разметка)."""
    one = len(names) == 1
    free = limit - used
    if limit and free > 0:
        now = f"Место освободилось: можно добавить ещё {free}"
    elif limit:
        now = f"У тебя теперь {used} из {limit} {plural_ru(limit, 'устройства', 'устройств', 'устройств')}"
    else:
        now = f"У тебя теперь {n_devices(used)}"
    return (f"📤 У профиля {holder} теперь своя подписка — "
            f"{'устройство' if one else 'устройства'} {names_list(names)} "
            f"{'перешло' if one else 'перешли'} в его профиль. {now}")


def account_link(kind: str, value: object) -> str:
    """Имя человека меткой ссылки на его Telegram; имени нет — «профиль»."""
    return link(kind, value, esc_q(name_of(value) or "профиль"))


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _device(s: Shown) -> str:
    return name_of(s.fields["device"])


@template(ev.evt_profile_blocked, variants=["device_by_admin"], roles=["user"])
def _dev_blocked_by_admin_owner(s: Shown) -> str:
    return manual_device_blocked_client(_device(s), by_admin=bool(s.get("by_admin", False)))


@template(ev.evt_profile_blocked, variants=["device_by_admin"], roles=["holder"])
def _dev_blocked_by_admin_holder(s: Shown) -> str:
    return friend_manual_blocked_text(_device(s), by_admin=bool(s.get("by_admin", False)))


@template(ev.evt_profile_blocked, variants=["device_by_owner"], roles=["user"])
def _dev_blocked_by_owner_owner(s: Shown) -> str:
    return manual_device_blocked_client(_device(s))


@template(ev.evt_profile_blocked, variants=["device_by_owner", "device_by_holder"], roles=["holder"])
def _dev_blocked_holder(s: Shown) -> str:
    return friend_manual_blocked_text(_device(s))


@template(ev.evt_profile_blocked, variants=["device_by_holder"], roles=["user"])
def _dev_blocked_by_holder_owner(s: Shown) -> str:
    return holder_blocked_owner_text(account_link("profile_tg", s.fields["holder"]), _device(s))


@template(ev.evt_profile_blocked, variants=["profile_by_admin"], roles=["user"])
def _profile_blocked_owner(s: Shown) -> str:
    return manual_client_blocked()


@template(ev.evt_profile_blocked, variants=["profile_by_admin"], roles=["holder"])
def _profile_blocked_holder(s: Shown) -> str:
    return friend_manual_blocked_text(_device(s), by_admin=True)


@template(ev.evt_profile_unblocked, variants=["device_by_holder"], roles=["user"])
def _dev_unblocked_by_holder_owner(s: Shown) -> str:
    return holder_unblocked_owner_text(account_link("profile_tg", s.fields["holder"]), _device(s))


@template(ev.evt_profile_unblocked, variants=["device_by_holder", "device"], roles=["holder"])
def _dev_unblocked_holder(s: Shown) -> str:
    return friend_manual_unblocked_text(_device(s))


@template(ev.evt_profile_unblocked, variants=["device"], roles=["user"])
def _dev_unblocked_owner(s: Shown) -> str:
    return manual_device_unblocked_client(_device(s))


@template(ev.evt_profile_unblocked, variants=["profile"], roles=["user"])
def _profile_unblocked_owner(s: Shown) -> str:
    return manual_client_unblocked()


@template(ev.evt_profile_unblocked, variants=["profile"], roles=["holder"])
def _profile_unblocked_holder(s: Shown) -> str:
    return friend_unblocked_text(_device(s))


@template(ev.evt_profile_terms_changed, variants=["device_limit"])
def _device_limit(s: Shown) -> str:
    return limit_changed_notice(num(s, "before"), num(s, "after"))


@template(ev.evt_profile_terms_changed, variants=["traffic_limit"])
def _traffic_limit(s: Shown) -> str:
    return traffic_limit_changed_notice(num(s, "before"), num(s, "after"))


@template(ev.evt_profile_terms_changed, variants=["period"])
def _period(s: Shown) -> str:
    end = when_or_none(s, "end")
    return period_changed_notice(None if end is None else moment.fmt_end_ui(end, s.tz, at_of(s)))


@template(ev.evt_profile_invite_activated, variants=["plain"])
def _activated(s: Shown) -> str:
    return activated_admin_notice(link("profile", s.fields["profile"], esc_q(name_of(s.fields["profile"]))),
                                  name_of(s.fields["account"]))


@template(ev.evt_profile_invite_activated, variants=["guest_upgraded"])
def _activated_guest(s: Shown) -> str:
    donor = s.fields["donor"]
    return (activated_admin_notice(link("profile", s.fields["profile"], esc_q(name_of(s.fields["profile"]))),
                                   name_of(s.fields["account"]))
            + guest_upgraded_admin_tail(link("profile", donor, esc_q(name_of(donor))), len(items(s, "moved")),
                                        num(s, "limit")))


@template(ev.evt_profile_guest_upgraded)
def _guest_upgraded(s: Shown) -> str:
    names = [name_of(d) for d in items(s, "moved")]
    return guest_upgraded_donor_notice(names, account_link("profile_tg", s.fields["profile"]),
                                       num(s, "used"), num(s, "limit"))
