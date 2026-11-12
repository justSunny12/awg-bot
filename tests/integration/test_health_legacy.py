"""Прежние имена здоровья хоста поверх модуля агента: события и признаки
уведомлений, «взведено» по доставке через модуль, сравнение процента с порогом
целым, отказ перезапуска с ответом службы, сборка модуля у гостевого экземпляра.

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
    notes = [services.check_resource_alerts(dict(HIGH)) for _ in range(_streak())][-1]
    assert [(n.kind, n.variant, n.force_sound, n.critical) for n in notes] == [
        (ev.evt_health_resource_high, "cpu", True, True)]
    notes[0].on_sent()
    assert services.db.get_state("res_alert_cpu") == "1", "доставка взводит тревогу в модуле"
    rec = [services.check_resource_alerts(dict(LOW)) for _ in range(_streak())][-1]
    assert [(n.kind, n.variant, n.force_sound, n.critical) for n in rec] == [
        (ev.evt_health_resource_recovered, "cpu", False, False)]
    rec[0].on_sent()
    assert services.db.get_state("res_alert_cpu") == "0"


def test_a_reading_just_under_the_threshold_is_the_norm(services):
    """С порогом сравнивается сам замер, а не число, которое покажет текст: 79,6 при пороге 80 — норма."""
    threshold = settings.get_int("resource_alerts.thresholds_percent.cpu", 80)
    edge = {"cpu": threshold - 0.4, "ram": 10, "disk": 10}
    for _ in range(_streak() + 2):
        assert services.check_resource_alerts(dict(edge)) == [], "замер ниже порога сочтён превышением"
    at = {"cpu": float(threshold), "ram": 10, "disk": 10}
    notes = [services.check_resource_alerts(dict(at)) for _ in range(_streak())][-1]
    assert [n.variant for n in notes] == ["cpu"], "замер на пороге — превышение, как прежде"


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
