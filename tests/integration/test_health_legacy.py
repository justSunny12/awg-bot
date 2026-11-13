"""Прежние имена здоровья хоста поверх модуля агента: события очереди, их срочность и
поля, «взведено» по доставке через модуль (действия после доставки сборки сервера),
сравнение процента с порогом целым, отказ перезапуска с ответом службы, сборка модуля
у гостевого экземпляра.

Цена ошибки: тревога ресурса без звука или отбой со звуком — администратора
будят не тем или не будят вовсе; доставка, не дошедшая до модуля, — тревога
повторяется каждым тактом; ответ службы хоста, потерянный по дороге, —
кнопка перезапуска молчит о причине; гость без модуля — его монитор и экраны
падают на первом же вопросе о живости.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.common import settings
from awgbot.proto import events as ev, events_load
from awgbot.util import timeutil
from tests import eventkit

pytestmark = pytest.mark.integration

HIGH = {"cpu": 95, "ram": 10, "disk": 10}
LOW = {"cpu": 10, "ram": 10, "disk": 10}


def _streak() -> int:
    return settings.get_int("app.monitoring.alert_streak", 5)


def test_the_resource_alert_is_loud_and_critical_and_the_recovery_is_plain(services):
    for _ in range(_streak()):
        assert services.check_resource_alerts(dict(HIGH)) == [], "тревога — событием, не уведомлением"
    (alarm,) = eventkit.queued(services)
    threshold = settings.get_int("resource_alerts.thresholds_percent.cpu", 80)
    assert (alarm.kind, alarm.variant, alarm.urgency, alarm.role) == (ev.evt_health_resource_high, "cpu",
                                                                      "critical", "admin")
    assert alarm.fields == {"value": 95, "threshold": threshold, "streak": _streak()}
    assert events_load.catalog()[alarm.kind].resolved(alarm.variant).mail_now, "письмо сразу — как прежде"
    assert services.db.get_state("res_alert_cpu") in (None, "0"), "взведено до доставки"
    eventkit.ack(services, alarm)
    assert services.db.get_state("res_alert_cpu") == "1", "доставка взводит тревогу в модуле"
    for _ in range(_streak()):
        services.check_resource_alerts(dict(LOW))
    (back,) = eventkit.queued(services)
    assert (back.kind, back.variant, back.urgency) == (ev.evt_health_resource_recovered, "cpu", "normal")
    assert back.fields == {"value": 10, "threshold": threshold}
    assert services.db.get_state("res_alert_cpu") == "1", "снято до доставки отбоя"
    eventkit.ack(services, back)
    assert services.db.get_state("res_alert_cpu") == "0"


@pytest.mark.parametrize("value", [92.0, 92.5, 93.5, 99.6])
def test_the_template_on_the_fields_says_the_words_of_the_place(services, value):
    """Слова шаблона на полях выпущенного события — те же, что место говорило прежней функцией
    (процент — целым, как его писали)."""
    from datetime import timezone

    from awgbot.render import events as render
    from awgbot.render import health as words
    hi = {"cpu": 10, "ram": value, "disk": 10}
    for _ in range(_streak()):
        services.check_resource_alerts(dict(hi))
    (alarm,) = eventkit.queued(services)
    threshold = settings.get_int("resource_alerts.thresholds_percent.ram", 80)
    shown = render.find(alarm.kind, alarm.variant, "admin").marked(alarm.fields, timezone.utc)
    assert shown == words.resource_high("ram", value, threshold, _streak())
    eventkit.ack(services, alarm)
    for _ in range(_streak()):
        services.check_resource_alerts(dict(LOW))
    (back,) = eventkit.queued(services)
    shown = render.find(back.kind, back.variant, "admin").marked(back.fields, timezone.utc)
    assert shown == words.resource_recovered("ram", 10, threshold)


def test_a_reading_just_under_the_threshold_is_the_norm(services):
    """С порогом сравнивается сам замер, а не число, которое покажет текст: 79,6 при пороге 80 — норма."""
    threshold = settings.get_int("resource_alerts.thresholds_percent.cpu", 80)
    edge = {"cpu": threshold - 0.4, "ram": 10, "disk": 10}
    for _ in range(_streak() + 2):
        assert services.check_resource_alerts(dict(edge)) == []
    assert eventkit.queued(services) == [], "замер ниже порога сочтён превышением"
    at = {"cpu": float(threshold), "ram": 10, "disk": 10}
    for _ in range(_streak()):
        services.check_resource_alerts(dict(at))
    assert [e.variant for e in eventkit.queued(services)] == ["cpu"], "замер на пороге — превышение, как прежде"


def test_the_server_table_arms_the_resource_named_by_the_variant_and_ignores_a_stranger(services, caplog):
    import dataclasses
    import logging

    from awgbot.agent import acks
    table = acks.server(services.agent)
    services.agent.events.emit(ev.evt_health_resource_high, "disk", {"value": 95, "threshold": 80, "streak": 5})
    (row,) = eventkit.queued(services)
    table["health.resource_armed"](row)
    assert services.db.get_state("res_alert_disk") == "1" and services.db.get_state("res_alert_cpu") in (None, "0")
    table["health.resource_disarmed"](row)
    assert services.db.get_state("res_alert_disk") == "0"
    caplog.set_level(logging.ERROR)
    table["health.resource_armed"](dataclasses.replace(row, variant="DUMMY"))   # не ресурс: строка ошибки
    assert services.db.get_state("res_alert_disk") == "0" and caplog.records


def test_the_downtime_alert_carries_its_event(services):
    assert services.service_failure_alerts(False) == [], "первый сбой — только начало простоя"
    minutes = settings.get_int("app.monitoring.service_failure_alert_minutes", 5)
    services.db.set_state("service_down_since",
                          timeutil.to_iso(timeutil.now() - datetime.timedelta(minutes=minutes + 1)))
    assert services.service_failure_alerts(False) == [], "алерт — событием, не уведомлением"
    [alert] = eventkit.queued(services, ev.evt_interface_service_stayed_down)
    assert (alert.variant, alert.urgency, alert.fields) == ("loud", "critical", {"minutes": minutes}), alert
    assert events_load.catalog()[alert.kind].resolved(alert.variant).mail_now, "письмо сразу — как прежде"


def test_a_refused_restart_answers_with_the_host_service_reply(services, monkeypatch):
    from awgbot.infra import awg
    done: list[str] = []
    monkeypatch.setattr(awg, "restart_server", lambda: done.append("restart"))
    assert services.restart_awg() == (True, "") and done == ["restart"]

    def refuse() -> None:
        raise awg.AwgError("DUMMY-host-reply")

    monkeypatch.setattr(awg, "restart_server", refuse)
    assert services.restart_awg() == (False, "DUMMY-host-reply")


def test_the_guest_builds_the_health_module_too(db, fake_awg, fake_routing, monkeypatch):
    from awgbot.common import config
    from awgbot.domain.services import Services
    monkeypatch.setattr(config, "GUEST", True)
    services = Services(db)
    assert services.agent.health is not None
    assert services.server_ok_cached() is True, "живость гостя — тем же путём фасада"
