"""Шаблоны событий подписки, трафика, профиля, устройств, интерфейса, файервола,
резолверов, переезда, здоровья и службы (`awgbot/render/*`) против прежних функций
текста.

Что стережём: прежняя функция по прежнему пути на значениях образца каталога даёт
ровно то, что шаблон тройки на тех же полях (метки ссылок — адресами по тому же
правилу, что строят прежние ссылки); прежние имена констант и функций — те же
объекты, что в `render`; тройки, у которых в коде нет слов, шаблона не получили.
Цена ошибки: бот и шаблон говорят разное, и после переключения мест выпуска на
события человек получает другой текст, чем сегодня.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest

from awgbot.agent.sshaccess.model import SshNote
from awgbot.bot.texts import common as bot_common
from awgbot.bot.texts import migration as bot_migration
from awgbot.bot.texts.admin import notices as admin_notices
from awgbot.bot.texts.client import activation, friends
from awgbot.bot.texts.gateway import bundle
from awgbot.bot.texts.settings import server as settings_server
from awgbot.domain.notices import adminaccess, firewall as fw_notes, migration as mig_notes
from awgbot.domain.notices import subscription as sub_notices, traffic as traffic_notices
from awgbot.domain.services import blocks, reconcile
from awgbot.domain.services.base import ServicesBase, _e as svc_e
from awgbot.domain.services.sshaccess import SshAccessMixin
from awgbot.domain.services.subscription import notes as sub_notes
from awgbot.domain.services.traffic import bonus
from awgbot.proto import events_load
from awgbot.render import (device, dns, events as rev, firewall, interface, migration, profile, screen, service,
                           subscription, traffic, words)
from awgbot.util import textfmt, timeutil
from awgbot.util.textfmt import atoms, base as textbase

pytestmark = pytest.mark.unit

TZ = timezone(timedelta(hours=5))
BOT = "example_bot"
HANDLE = "example_user"
AREAS = ("subscription", "traffic", "profile", "device", "interface", "firewall", "dns", "migration", "health",
         "service")


def _href(kind: str, ident: int) -> str | None:
    """Адрес метки — тем же правилом, что прежние ссылки бота."""
    if kind == "profile":
        return f"https://t.me/{BOT}?start=cl-{ident}"
    if kind == "device":
        return f"https://t.me/{BOT}?start=dev-{ident}"
    if kind in ("profile_tg", "participant_tg"):
        return f"https://t.me/{HANDLE}"
    return None


@pytest.fixture
def frozen(monkeypatch):
    """Пояс показа — пояс эталонов, «сейчас» — момент образца."""
    at = events_load.catalog()["evt_subscription_extended"].sample("dated")["at"]
    monkeypatch.setattr(timeutil, "TZ", TZ)
    monkeypatch.setattr(timeutil, "now", lambda: timeutil.parse_iso(str(at)))


def _services() -> ServicesBase:
    sb = ServicesBase.__new__(ServicesBase)
    sb.bot_username = BOT
    return sb


def _person(ref: dict) -> SimpleNamespace:
    return SimpleNamespace(id=ref["id"], name=ref["name"], tg_id=900 + ref["id"], tg_name="", tg_username=HANDLE)


def _dev(s: dict) -> SimpleNamespace:
    d = s.get("device") or {"id": 40, "name": "Ноутбук"}
    holder = s.get("holder") or {"id": 0, "name": ""}
    owner = s.get("owner") or {"id": 0, "name": ""}
    return SimpleNamespace(id=d["id"], name=d["name"], holder_tg_name="", holder_name=holder["name"],
                           holder_tg_id=1, holder_tg_username=HANDLE, owner_tg_name="", owner_name=owner["name"],
                           owner_tg_id=1, owner_tg_username=HANDLE)


def _end(s: dict):
    return timeutil.parse_iso(s["end"]) if s.get("end") else None


def _credit(s: dict, monkeypatch):
    monkeypatch.setattr(sub_notices.settings, "get_int", lambda key, default=0: s["credit_full"])
    return SimpleNamespace(kind=s["credit_kind"], before=s["credit_before"], after=s["credit_after"],
                           cap=s["credit_cap"], reason=s["credit_reason"])


def _rec(s: dict) -> dict:
    rec = {"by": {"channel": s.get("by_channel"), "user": s.get("by_user")}, "seconds": s.get("seconds"),
           "allow": s.get("allow"), "was": s.get("was")}
    if "returned" in s:
        rec["now"] = s["returned"]
    if s.get("ended_by"):
        rec["ended_by"] = {"channel": s["ended_by"]}
    return rec


sb = _services()

# прежний путь тройки: (образец полей, monkeypatch) → текст
OLD = {
    ("evt_subscription_expired", "", "user"): lambda s, m: traffic_notices._TXT_EXPIRED_CLIENT,
    ("evt_subscription_expired", "", "holder"): lambda s, m: blocks._friend_blocked_text(
        s["device"]["name"], sb.cl_link(_person(s["profile"]))),
    ("evt_subscription_expired", "", "admin"): lambda s, m: traffic_notices._TXT_EXPIRED_ADMIN.format(
        name=sb.cl_link(_person(s["profile"]))),
    ("evt_subscription_expires_soon", "plain", "user"): lambda s, m: traffic_notices._TXT_EXPIRING_CLIENT.format(
        label=s["label"]),
    ("evt_subscription_expires_soon", "grace_offer", "user"):
        lambda s, m: traffic_notices._TXT_EXPIRING_CLIENT_GRACE.format(label=s["label"],
                                                                      days=textfmt._days(s["grace_days"])),
    ("evt_subscription_expires_soon", "plain", "admin"): lambda s, m: traffic_notices._TXT_EXPIRING_ADMIN.format(
        name=sb.cl_link(_person(s["profile"])), label=s["label"]),
    ("evt_subscription_extended", "dated", "user"): lambda s, m: sub_notes._extended(
        SimpleNamespace(end=s["end"], credit=_credit(s, m))),
    ("evt_subscription_extended", "forever", "user"): lambda s, m: sub_notes._extended(
        SimpleNamespace(end=None, credit=_credit(s, m))),
    ("evt_subscription_extended", "dated", "holder"): lambda s, m: blocks._friend_unblocked_text(s["device"]["name"]),
    ("evt_subscription_extended", "forever", "holder"): lambda s, m: blocks._friend_unblocked_text(s["device"]["name"]),
    ("evt_subscription_paused", "", "holder"): lambda s, m: sub_notes._pause_friend_started(s["device"]["name"]),
    **{("evt_subscription_resumed", v, "holder"): (lambda s, m: sub_notes._pause_friend_ended(s["device"]["name"]))
       for v in ("auto", "email_code", "by_admin")},
    ("evt_subscription_resumed", "auto", "user"): lambda s, m: sub_notes._pause_auto_ended_client(s["days"], _end(s)),
    ("evt_subscription_resumed", "email_code", "user"): lambda s, m: sub_notes._pause_by_code_client(s["days"]),
    ("evt_subscription_resumed", "by_admin", "user"): lambda s, m: admin_notices.pause_lifted_notice(_end(s)),
    ("evt_subscription_grace_taken", "", "admin"): lambda s, m: activation.grace_activated_admin(
        textbase.profile_link(_person(s["profile"]), BOT), s["days"]),
    # профиль
    ("evt_profile_blocked", "device_by_admin", "user"): lambda s, m: blocks._manual_device_blocked_client(
        s["device"]["name"], by_admin=s["by_admin"]),
    ("evt_profile_blocked", "device_by_admin", "holder"): lambda s, m: blocks._friend_manual_blocked_text(
        s["device"]["name"], by_admin=s["by_admin"]),
    ("evt_profile_blocked", "device_by_owner", "user"): lambda s, m: blocks._manual_device_blocked_client(
        s["device"]["name"]),
    ("evt_profile_blocked", "device_by_owner", "holder"): lambda s, m: blocks._friend_manual_blocked_text(
        s["device"]["name"]),
    ("evt_profile_blocked", "device_by_holder", "holder"): lambda s, m: blocks._friend_manual_blocked_text(
        s["device"]["name"]),
    ("evt_profile_blocked", "device_by_holder", "user"): lambda s, m: blocks._holder_blocked_owner_text(_dev(s)),
    ("evt_profile_blocked", "profile_by_admin", "user"): lambda s, m: blocks._manual_client_blocked(),
    ("evt_profile_blocked", "profile_by_admin", "holder"): lambda s, m: blocks._friend_manual_blocked_text(
        s["device"]["name"], by_admin=True),
    ("evt_profile_unblocked", "device_by_holder", "user"): lambda s, m: blocks._holder_unblocked_owner_text(_dev(s)),
    ("evt_profile_unblocked", "device_by_holder", "holder"): lambda s, m: blocks._friend_manual_unblocked_text(
        s["device"]["name"]),
    ("evt_profile_unblocked", "device", "holder"): lambda s, m: blocks._friend_manual_unblocked_text(
        s["device"]["name"]),
    ("evt_profile_unblocked", "device", "user"): lambda s, m: blocks._manual_device_unblocked_client(
        s["device"]["name"]),
    ("evt_profile_unblocked", "profile", "user"): lambda s, m: blocks._manual_client_unblocked(),
    ("evt_profile_unblocked", "profile", "holder"): lambda s, m: blocks._friend_unblocked_text(s["device"]["name"]),
    ("evt_profile_terms_changed", "device_limit", "user"): lambda s, m: activation.limit_changed_notice(
        s["before"], s["after"]),
    ("evt_profile_terms_changed", "traffic_limit", "user"): lambda s, m: admin_notices.traffic_limit_changed_notice(
        s["before"], s["after"]),
    ("evt_profile_terms_changed", "period", "user"): lambda s, m: admin_notices.period_changed_notice(_end(s)),
    ("evt_profile_invite_activated", "plain", "admin"): lambda s, m: admin_notices.activated_admin_notice(
        _person(s["profile"]), s["account"]["name"], BOT),
    ("evt_profile_invite_activated", "guest_upgraded", "admin"): lambda s, m: (
        admin_notices.activated_admin_notice(_person(s["profile"]), s["account"]["name"], BOT)
        + friends.guest_upgraded_admin_tail(_person(s["donor"]), s["moved"], s["limit"], BOT)),
    ("evt_profile_guest_upgraded", "", "user"): lambda s, m: friends.guest_upgraded_donor_notice(
        [SimpleNamespace(**d) for d in s["moved"]], _person(s["profile"]), s["used"], s["limit"]),
    # устройства
    ("evt_device_added", "by_admin", "user"): lambda s, m: admin_notices.reassign_recipient_notice(
        s["device"]["name"], s["used"], s["limit"]),
    ("evt_device_handed_over", "", "user"): lambda s, m: friends.friend_activated_host_notice(
        s["device"]["name"], textbase.tg_link(s["holder"]["name"], 1, HANDLE)),
    ("evt_device_reassigned", "to", "user"): lambda s, m: admin_notices.reassign_recipient_notice(
        s["device"]["name"], s["used"], s["limit"]),
    ("evt_device_reassigned", "to", "admin"): lambda s, m: admin_notices.reassign_recipient_notice(
        s["device"]["name"], s["used"], s["limit"], recipient_is_admin=True),
    ("evt_device_reassigned", "to_with_slot", "user"): lambda s, m: admin_notices.reassign_recipient_notice_with_slot(
        s["device"]["name"], s["used"], s["limit"]),
    ("evt_device_reassigned", "to_with_slot", "admin"): lambda s, m:
        admin_notices.reassign_recipient_notice_with_slot(s["device"]["name"], s["used"], s["limit"],
                                                          recipient_is_admin=True),
    ("evt_device_reassigned", "from", "user"): lambda s, m: admin_notices.reassign_donor_notice(
        s["device"]["name"], s["used"], s["limit"]),
    ("evt_device_reassigned", "from", "admin"): lambda s, m: admin_notices.reassign_donor_notice(
        s["device"]["name"], s["used"], s["limit"]),
    ("evt_device_reassigned", "holder", "holder"): lambda s, m: friends.lent_device_reassigned_notice(
        s["device"]["name"]),
    ("evt_device_removed", "by_holder", "user"): lambda s, m: friends.lent_device_deleted_by_holder_notice(
        _dev(s), s["used"], s["limit"]),
    ("evt_device_removed", "by_admin", "holder"): lambda s, m: friends.lent_device_deleted_by_admin_notice(_dev(s)),
    ("evt_device_removed", "profile_deleted", "holder"): lambda s, m: friends.lent_device_deleted_by_admin_notice(
        _dev(s)),
    ("evt_device_removed", "by_owner", "holder"): lambda s, m: friends.lent_device_deleted_by_owner_notice(_dev(s)),
    # интерфейс
    ("evt_interface_config_changed_outside", "peer_gone", "admin"): lambda s, m: reconcile._TXT_PEER_GONE.format(
        name=svc_e(s["device"]), client=sb.cl_link(_person(s["profile"]))),
    ("evt_interface_config_changed_outside", "peer_gone", "holder"): lambda s, m: reconcile._TXT_FRIEND_DEVICE_GONE,
    ("evt_interface_foreign_peer_found", "", "admin"): lambda s, m: reconcile._TXT_UNKNOWN_PEER.format(
        ip=s["address"]),
    ("evt_interface_service_down", "", "admin"): lambda s, m: bot_common.HB_SERVER_DOWN,
    ("evt_interface_service_up", "", "admin"): lambda s, m: bot_common.HB_SERVER_UP,
    # файервол
    ("evt_firewall_applied_unconfirmed", "", "admin"): lambda s, m: fw_notes.trial_started(_rec(s)),
    ("evt_firewall_change_confirmed", "", "admin"): lambda s, m: fw_notes.trial_outcome("confirmed", _rec(s)),
    ("evt_firewall_rolled_back", "cancelled", "admin"): lambda s, m: fw_notes.trial_outcome("rolled", _rec(s)),
    ("evt_firewall_rolled_back", "expired", "admin"): lambda s, m: fw_notes.trial_outcome("expired", _rec(s)),
    ("evt_firewall_rolled_back", "cut", "admin"): lambda s, m: fw_notes.trial_outcome("cut", _rec(s)),
    ("evt_firewall_ssh_port_followed", "server", "admin"): lambda s, m: SshAccessMixin._ssh_note(SshNote(
        "port_followed", conf=s["before"], listening=s["after"], owner=s["owner"])).text,
    ("evt_firewall_ssh_port_locked", "", "admin"): lambda s, m: SshAccessMixin._ssh_note(SshNote(
        "port_locked", conf=s["conf"], listening=s["listening"])).text,
    ("evt_firewall_ssh_open_to_all", "", "admin"): lambda s, m: SshAccessMixin._ssh_note(SshNote(
        "open", names=tuple(s["names"]))).text,
    # резолверы
    ("evt_dns_private_offered", "", "admin"): lambda s, m: settings_server.private_dns_offer(s["address"]),
    # переезд
    ("evt_migration_device_moved", "", "user"): lambda s, m: mig_notes.migration_hello(s["device"]["name"]),
    ("evt_migration_device_moved", "", "holder"): lambda s, m: mig_notes.migration_hello(s["device"]["name"]),
    ("evt_migration_ready", "", "admin"): lambda s, m: mig_notes.migration_ready(SimpleNamespace(
        clients_done=s["profiles_done"], clients_total=s["profiles_total"], devices_done=s["devices_done"],
        devices_total=s["devices_total"])),
    ("evt_migration_needed", "interface_pending", "admin"): lambda s, m: bot_migration.migration_generation_pending(),
    ("evt_migration_needed", "ready", "admin"): lambda s, m: bot_migration.migration_needed(
        s["generation"], s["applied"]),
    # здоровье
    ("evt_health_host_rebooted", "server", "admin"): lambda s, m: bundle.host_rebooted(s["host"], "бота"),
    ("evt_health_host_rebooted", "gateway", "admin"): lambda s, m: bundle.host_rebooted(s["host"], "агента"),
    # служба
    ("evt_service_admin_access_changed", "first", "admin"): lambda s, m: adminaccess.changed(
        "first", adminaccess.account(0, s["account_name"], s["account_handle"])),
    ("evt_service_admin_access_changed", "added", "admin"): lambda s, m: adminaccess.changed(
        "added", adminaccess.account(0, s["account_name"], s["account_handle"])),
    ("evt_service_admin_access_changed", "replaced", "admin"): lambda s, m: adminaccess.changed(
        "replaced", adminaccess.account(0, s["account_name"], s["account_handle"])),
    ("evt_service_admin_access_changed", "dropped", "admin"): lambda s, m: adminaccess.changed(
        "dropped", "", dropped=True),
}

# трафик: имя устройства и профиля — ссылками прежнего помощника, «до» — 1-е следующего месяца
_DEV = lambda s: sb.dev_link(SimpleNamespace(id=s["device"]["id"], name=s["device"]["name"]))  # noqa: E731
_CL = lambda s: sb.cl_link(_person(s["profile"]))  # noqa: E731
_UNTIL = lambda s: timeutil.first_of_next_month_str()  # noqa: E731
OLD.update({
    ("evt_traffic_quota_exceeded", "admin_device", "admin"): lambda s, m: traffic_notices._admin_dev_over_text(_DEV(s)),
    ("evt_traffic_quota_exceeded", "admin_profile", "admin"): lambda s, m: traffic_notices._admin_self_over_text(),
    ("evt_traffic_quota_exceeded", "device", "user"): lambda s, m: traffic_notices._dev_over_text(_DEV(s), _UNTIL(s)),
    ("evt_traffic_quota_exceeded", "device", "holder"): lambda s, m: traffic_notices._dev_over_text(_DEV(s), _UNTIL(s)),
    ("evt_traffic_quota_exceeded", "profile", "holder"): lambda s, m: traffic_notices._dev_over_text(
        _DEV(s), _UNTIL(s)),
    ("evt_traffic_quota_exceeded", "profile_no_bonus", "holder"): lambda s, m: traffic_notices._dev_over_text(
        _DEV(s), _UNTIL(s)),
    ("evt_traffic_quota_exceeded", "handed_device", "user"): lambda s, m: traffic_notices._friend_dev_over_host_text(
        _DEV(s), _UNTIL(s)),
    ("evt_traffic_quota_exceeded", "profile", "user"): lambda s, m: traffic_notices._cli_over_text(_UNTIL(s)),
    ("evt_traffic_quota_exceeded", "profile", "admin"): lambda s, m: traffic_notices._cli_over_admin_text(_CL(s)),
    ("evt_traffic_quota_exceeded", "profile_no_bonus", "user"): lambda s, m: traffic_notices._cli_limit_off_text(
        _UNTIL(s)),
    ("evt_traffic_quota_exceeded", "profile_no_bonus", "admin"):
        lambda s, m: traffic_notices._cli_limit_off_admin_text(_CL(s)),
    ("evt_traffic_quota_warning", "device", "user"): lambda s, m: traffic_notices._dev_warn_text(_DEV(s), s["percent"]),
    ("evt_traffic_quota_warning", "device", "holder"): lambda s, m: traffic_notices._dev_warn_text(
        _DEV(s), s["percent"]),
    ("evt_traffic_quota_warning", "profile", "user"): lambda s, m: traffic_notices._cli_warn_text(s["percent"]),
    ("evt_traffic_bonus_granted", "", "user"): lambda s, m: traffic_notices._cli_bonus_text(
        bonus.gb_text(s["amount"]), _UNTIL(s)),
    ("evt_traffic_bonus_granted", "", "admin"): lambda s, m: traffic_notices._cli_bonus_admin_text(
        _CL(s), bonus.gb_text(s["amount"]),
        bonus.admin_note(bonus.BonusSpec(s["bonus_kind"], pct=s["bonus_pct"], cap=s["bonus_cap"]), s["amount"],
                         s["limit"])),
    ("evt_traffic_month_reset", "", "user"): lambda s, m: traffic_notices._reset_client_text(s["limit"], ["x"]),
    ("evt_traffic_month_reset", "", "holder"): lambda s, m: traffic_notices._reset_friend_text(
        [f"{d['name']} — {traffic_notices._gb_limit(lim)}" for d, lim in zip(s["devices"], s["device_limits"])]),
})

# место выпуска строит текст строкой на месте — сверяются слова render с образцом (их сверку с прежней
# строкой делает тот же тест через прежнее место, где оно зовёт эти функции)
NO_OLD_FUNCTION = {
    ("evt_firewall_ssh_port_followed", "gateway", "admin"), ("evt_firewall_ssh_port_followed", "reassert_failed", "admin"),
    ("evt_dns_resolver_down", "unit_inactive", "admin"), ("evt_dns_resolver_down", "no_answer", "admin"),
    ("evt_dns_resolver_restored", "", "admin"), ("evt_dns_admin_resolver_down", "", "admin"),
    ("evt_dns_admin_resolver_restored", "", "admin"), ("evt_interface_service_stayed_down", "", "admin"),
    *((k, v, "admin") for k in ("evt_health_resource_high", "evt_health_resource_recovered")
      for v in ("cpu", "ram", "disk")),
    *((k, "", "admin") for k in ("evt_health_kernel_module_missing", "evt_health_kernel_module_restored",
                                 "evt_health_power_low", "evt_health_power_restored", "evt_health_overheat",
                                 "evt_health_overheat_cleared")),
}

# тройки области, у которых в коде нет слов этому адресату (или слова несут секрет / готовую разметку) —
# шаблона им нет
WITHOUT_TEMPLATE = {
    ("evt_subscription_expires_soon", "grace_offer", "admin"), ("evt_subscription_paused", "", "user"),
    ("evt_traffic_quota_exceeded", "admin_device", "user"), ("evt_traffic_quota_exceeded", "admin_device", "holder"),
    ("evt_traffic_quota_exceeded", "device", "admin"), ("evt_traffic_quota_exceeded", "handed_device", "holder"),
    ("evt_traffic_quota_exceeded", "handed_device", "admin"), ("evt_traffic_quota_exceeded", "admin_profile", "user"),
    ("evt_traffic_quota_exceeded", "admin_profile", "holder"), ("evt_traffic_quota_warning", "profile", "holder"),
    ("evt_device_admin_bootstrap", "", "admin"), ("evt_device_reassigned", "to", "holder"),
    ("evt_device_reassigned", "to_with_slot", "holder"), ("evt_device_reassigned", "from", "holder"),
    ("evt_device_reassigned", "holder", "user"), ("evt_device_reassigned", "holder", "admin"),
    ("evt_device_removed", "by_holder", "holder"), ("evt_device_removed", "by_admin", "user"),
    ("evt_device_removed", "profile_deleted", "user"), ("evt_device_removed", "by_owner", "user"),
    ("evt_health_startup_remarks", "", "admin"), ("evt_service_action_log_trimmed", "", "admin"),
}


def _mine() -> set[tuple[str, str, str]]:
    return {t for t in rev.triples() if t[0].split("_")[1] in AREAS}


def test_every_triple_of_the_areas_is_either_templated_or_named_as_wordless():
    registered = {t for t in rev.registered() if t[0].split("_")[1] in AREAS}
    assert registered | WITHOUT_TEMPLATE == _mine()
    assert not registered & WITHOUT_TEMPLATE


def test_every_template_of_the_areas_is_checked_against_its_old_path_or_named():
    registered = {t for t in rev.registered() if t[0].split("_")[1] in AREAS}
    assert registered == set(OLD) | NO_OLD_FUNCTION
    assert not set(OLD) & NO_OLD_FUNCTION


@pytest.mark.parametrize("key", sorted(OLD), ids=lambda k: ".".join(x for x in k if x))
def test_the_old_path_gives_what_the_template_gives(key, frozen, monkeypatch):
    kind, variant, role = key
    sample = events_load.catalog()[kind].sample(variant)
    marked = rev.registered()[key].marked(sample, TZ)
    assert rev.resolve_refs(marked, _href) == OLD[key](sample, monkeypatch)


def test_a_link_without_an_address_stays_its_text():
    """Ссылку поставить нельзя (бота не знаем) — остаётся имя, как у прежних помощников без имени бота."""
    key = ("evt_subscription_expired", "", "admin")
    sample = events_load.catalog()[key[0]].sample()
    marked = rev.registered()[key].marked(sample, TZ)
    plain_sb = ServicesBase.__new__(ServicesBase)
    plain_sb.bot_username = ""
    assert rev.resolve_refs(marked, lambda kind, ident: None) == traffic_notices._TXT_EXPIRED_ADMIN.format(
        name=plain_sb.cl_link(_person(sample["profile"])))


@pytest.mark.parametrize("name", ["DUMMY <b>&", 'DUMMY "q" \'a\''])
def test_names_are_escaped_as_the_old_texts_escaped_them(name, frozen, monkeypatch):
    """Имя с разметкой и кавычками: шаблон экранирует так же, как прежняя функция этого текста."""
    for key in (("evt_subscription_expired", "", "holder"), ("evt_device_removed", "by_owner", "holder"),
                ("evt_profile_guest_upgraded", "", "user"), ("evt_traffic_quota_warning", "device", "user"),
                ("evt_interface_config_changed_outside", "peer_gone", "admin")):
        sample = events_load.catalog()[key[0]].sample(key[1])
        for field in ("device", "profile", "owner", "moved"):
            if isinstance(sample.get(field), dict):
                sample[field] = {**sample[field], "name": name}
            elif isinstance(sample.get(field), list):
                sample[field] = [{**d, "name": name} for d in sample[field]]
        if isinstance(sample.get("device"), str):
            sample["device"] = name
        marked = rev.registered()[key].marked(sample, TZ)
        assert rev.resolve_refs(marked, _href) == OLD[key](sample, monkeypatch), key


def test_the_old_names_are_the_render_objects():
    same = [
        (traffic_notices._TXT_EXPIRING_ADMIN, subscription.TXT_EXPIRING_ADMIN),
        (traffic_notices._left_label, subscription.left_label),
        (traffic_notices._dev_over_text, traffic.dev_over_text), (traffic_notices._gb_limit, traffic.gb_limit),
        (bonus.gb_text, traffic.gb_text), (sub_notices._pause_kind_ru, subscription.pause_kind_ru),
        (blocks._friend_blocked_text, profile.friend_blocked_text),
        (blocks._manual_client_blocked, profile.manual_client_blocked),
        (friends.lent_device_reassigned_notice, device.lent_device_reassigned_notice),
        (friends.friend_activated_host_notice, device.friend_activated_host_notice),
        (friends._names_list, profile.names_list),
        (admin_notices.reassign_donor_notice, device.reassign_donor_notice),
        (fw_notes.CHANNELS, firewall.CHANNELS), (fw_notes.span, firewall.span),
        (reconcile._TXT_PEER_GONE, interface.TXT_PEER_GONE), (bot_common.HB_SERVER_UP, interface.HB_SERVER_UP),
        (mig_notes.migration_hello, migration.migration_hello),
        (bot_migration.migration_needed, migration.migration_needed),
        (adminaccess.account, service.account),
        (settings_server.private_dns_offer, dns.private_dns_offer),
        (settings_server.PRIVATE_DNS_WHAT, dns.PRIVATE_DNS_WHAT),
        (textfmt._days, words.days), (atoms.head, screen.head), (textbase.details, screen.details),
    ]
    for old, new in same:
        assert old is new, (old, new)


def test_moved_time_formatters_answer_as_the_shared_ones(frozen):
    from awgbot.render import moment
    now = timeutil.now()
    for shift in (0, 1, 2, 20, 40, 400, -1):
        at = now + timedelta(days=shift, hours=3)
        assert timeutil.fmt_end_ui(at) == moment.fmt_end_ui(at, TZ, now)
        assert timeutil.fmt_dt_ui(at) == moment.fmt_dt_ui(at, TZ, now)
        assert timeutil.fmt_dt_ui(at, year=True, seconds=True) == moment.fmt_dt_ui(at, TZ, now, year=True,
                                                                                   seconds=True)

