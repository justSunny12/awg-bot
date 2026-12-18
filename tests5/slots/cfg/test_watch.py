"""Настройки наблюдения и почта шлюза — от сервера: раздел `watch` и раздел `mail` документа (сторона сервера).

Сервер — единственный источник мониторинга, уведомлений и почты шлюза: раздел `watch` несёт действующие значения
настроек сервера под именами ключей шлюза (`desired.WATCH_FROM`; период замера — опрос сервера, громкость тревоги
линка — громкость тревоги простоя) и пояс показа; раздел `mail` — ящик сервера или явное «ящика нет».

Цена ошибки: смена порога на сервере не доходит до шлюза, пока не сменится что-то ещё в документе; «не прочитал
ящик» сервера уезжает «ящика нет» — шлюз снимает рабочий ящик; значение, которое шлюз отвергнет, отравляет документ
целиком.
"""
from __future__ import annotations

from awgbot.agent.roles import defs
from awgbot.agent.slots import jobs as slots_jobs
from awgbot.agent.slots import model as m
from awgbot.agent.slots.cfg import desired
from awgbot.agent.wire.gwchan import doc

from ._make import MAIL, Sess, first_doc, mail_on, settled


def _doc(w, n=1):
    w.usable_slot(n)
    return first_doc(Sess(w, n))


def test_the_watch_section_carries_the_server_values_under_the_gateway_keys(w):
    w.low.server_conf.update({"app.scheduler.monitor_minutes": 7, "app.monitoring.service_failure_alert_loud": False,
                              "resource_alerts.thresholds_percent.cpu": 91, "app.gateway.temp_alert_c": 66})
    w.low.mail.reset("fallback_on").answer("fallback_on", True)
    d = _doc(w)
    assert d.watch is not None and set(d.watch) == set(doc.WATCH_KEYS)
    assert d.watch["app.gateway.monitor_minutes"] == 7, "период замера шлюза — не опрос сервера"
    assert "app.gateway.link_alert_loud" not in d.watch, "о лежащем линке говорит сервер — звук шлюзу не нужен"
    assert d.watch["resource_alerts.thresholds_percent.cpu"] == 91 and d.watch["app.gateway.temp_alert_c"] == 66
    assert d.watch["notifications.email_fallback"] is True
    assert d.watch["app.timezone"] == "Europe/Moscow"


def test_the_gateway_link_liveness_threshold_does_not_travel(w):
    """Порог «линк жив» шлюза — рабочее правило (живость, поиск при смене ключей), не порог тревоги простоя."""
    d = _doc(w)
    assert d.watch is not None and "app.gateway.handshake_max_age" not in d.watch
    assert "app.gateway.handshake_max_age" not in desired.WATCH_FROM


def test_a_zone_name_outside_the_zone_base_goes_empty(w):
    """Пояс хоста сервера без имени в базе поясов («UTC+5») шлюз не разобрал бы: едет пусто — пояс его хоста."""
    w.low.zone_name = "UTC+5"
    d = _doc(w)
    assert d.watch is not None and d.watch["app.timezone"] == ""


def test_an_unread_server_setting_drops_the_watch_section_only(w):
    del w.low.server_conf["resource_alerts.thresholds_percent.ram"]
    d = _doc(w)
    assert d.watch is None, "раздел ушёл без значения сервера"
    assert d.env is not None and d.mail == doc.NO_MAIL, "отказ одного раздела унёс остальные"


def test_a_server_value_the_gateway_would_refuse_drops_the_watch_section(w):
    w.low.server_conf["app.monitoring.alert_streak"] = [5]
    assert _doc(w).watch is None


def test_settings_that_cannot_be_read_drop_the_watch_section(w):
    w.low.settings.reset("values").raises("values", RuntimeError("settings"))
    d = _doc(w)
    assert d.watch is None and d.env is not None


def test_an_unread_server_mailbox_is_not_no_mailbox(w):
    """Ящик сервера не прочитан — раздела `mail` нет: «не знаю» не снимает ящик шлюза."""
    w.low.mail.reset("secret").raises("secret", RuntimeError("database is locked"))
    d = _doc(w)
    assert d.mail is None, "непрочитанный ящик уехал шлюзу «ящика нет»"
    assert d.env is not None


def test_no_mailbox_and_the_mailbox_both_travel(w):
    assert _doc(w).mail == doc.NO_MAIL
    w.usable_slot(2)
    mail_on(w)
    assert first_doc(Sess(w, 2)).mail == doc.MailSec(login=MAIL.login, password=MAIL.password,
                                                     imap_host=MAIL.imap_host, imap_port=MAIL.imap_port,
                                                     smtp_host=MAIL.smtp_host, smtp_port=MAIL.smtp_port)


def test_e_mail_alarms_go_on_only_with_a_mailbox(w):
    """Ящик сняли, а ключ аварий на e-mail остался включённым: шлюз такое значение без ящика не примет и отвергнет
    раздел целиком — едет «включены и ящик есть» (`notify.mail.fallback_on`), а не голый ключ."""
    w.low.server_conf["notifications.email_fallback"] = True
    w.low.mail.reset("fallback_on").answer("fallback_on", False)
    d = _doc(w)
    assert d.mail == doc.NO_MAIL and d.watch is not None
    assert d.watch["notifications.email_fallback"] is False, "аварии на e-mail едут включёнными без ящика"
    assert "notifications.email_fallback" not in desired.WATCH_FROM


def test_an_unread_alarm_switch_drops_the_watch_section(w):
    w.low.mail.reset("fallback_on").raises("fallback_on", RuntimeError("database is locked"))
    assert _doc(w).watch is None


# ── смена настройки на сервере ───────────────────────────────────────────────

def _owners() -> dict[str, str]:
    """Ключ настройки сервера → модуль, который его объявляет в роли сервера."""
    return {s.key: d.name for d in defs("server") for s in getattr(d.model, "SETTINGS", ())}


def test_every_source_setting_wakes_the_delivery_or_is_a_reaction_of_the_slots():
    """Запись любой настройки, которая едет шлюзам, будит такт доставки (владелец — в `wake`) или зовёт реакцию
    самих слотов: иначе смена дошла бы до шлюза только с периодом опроса."""
    owners = _owners()
    for src in desired.WATCH_FROM.values():
        owner = owners.get(src)
        assert owner is not None, f"{src} не объявлен в роли сервера"
        if owner == "slots":
            assert src == m.TEMP_ALERT_C.key
        else:
            assert owner in slots_jobs.DELIVER_WAKE, f"запись {src} ({owner}) не будит доставку документа"
    # пояс показа — ключ модуля настроек за ядро; аварии на e-mail — ящик и ключ модуля почты
    assert owners[desired.WATCH_ZONE] == "settings" and "settings" in slots_jobs.DELIVER_WAKE
    assert owners[desired.WATCH_FALLBACK] == "notify.mail" and "notify.mail" in slots_jobs.DELIVER_WAKE


def test_a_changed_threshold_goes_to_the_gateway_at_once(w):
    """Администратор сменил порог температуры шлюзов: реакция слотов — пересчёт и документ шлюзу на связи."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    start = len(s.got)
    w.low.server_conf["app.gateway.temp_alert_c"] = 61
    w.built.setting_reacts[m.TEMP_ALERT_C.key]()
    got = [msg for msg in s.got[start:] + s.settle() if msg.kind == "cfg"]
    assert got and got[-1].body["watch"]["app.gateway.temp_alert_c"] == 61, "новый порог не уехал шлюзу"
    assert "env" not in got[-1].body or got[-1].body["gen"] > d.gen


def test_a_changed_setting_goes_with_the_delivery_tick(w):
    """Владелец чужой настройки записал её — такт доставки (его будит запись) везёт новое значение."""
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    start = len(s.got)
    w.low.server_conf["resource_alerts.enabled"] = False
    w.tick("slots.deliver")
    got = [msg for msg in s.got[start:] + s.settle() if msg.kind == "cfg"]
    assert got and got[-1].body["watch"]["resource_alerts.enabled"] is False
    assert w.slots.cfg(1).gen > d.gen
