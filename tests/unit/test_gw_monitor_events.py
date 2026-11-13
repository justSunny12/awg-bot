"""Серии монитора шлюза — событиями очереди (agent/gw/mon/_alerts.py, agent/acks.py `gateway`).

Тревога серии выпускается каждым тактом, пока она не «взведена»; «взведено» ставит
действие после доставки (`gw.streak_armed`), снимает — доставка отбоя
(`gw.streak_disarmed`). У шлюза без бота подтверждать некому: оба действия исполняются при
выпуске. Тревога, которую такт повторяет, пока она не дошла, в очереди одна. Серия линка
остаётся прежним уведомлением: её звук решает настройка «простой со звуком». События серий
пишутся той же транзакцией, что счётчики такта.

Цена ошибки: «взведено» до доставки — тревога, не дошедшая при лежащей сети, не повторится,
а первым словом придёт отбой; без «взведено» по доставке — тревога каждые три минуты; у
шлюза без бота — вторая беда молчит; N одинаковых тревог после возврата связи; событие,
пережившее откат такта, — тревога без счётчиков, которые её решили.
"""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from awgbot.agent import acks
from awgbot.common import config, settings
from awgbot.domain.gateway import GatewayServices, GwCheck, GwStatus
from awgbot.infra.db import Database
from awgbot.proto import events as ev
from awgbot.runtime import eventmail
from tests import eventkit

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", 4242)


@pytest.fixture()
def svc(tmp_path):
    d = Database(tmp_path / "gw.db")
    d.init_schema()
    return GatewayServices(d)


def _status(**kw) -> GwStatus:
    st = GwStatus(link_up=True, handshake_age=10.0, checks=[GwCheck("MASQUERADE", True)], temp=50.0, disk=30.0,
                  throttled={"raw": 0, "now": [], "ever": []}, module_version="v", srcversion="s", kernels_total=3,
                  egress_ms=25.0, egress_ok=True, egress_src="проба")
    for k, v in kw.items():
        setattr(st, k, v)
    return st


@dataclass
class _Box:
    status: GwStatus


@pytest.fixture()
def box(svc, monkeypatch):
    """Статус такта под рукой теста; политика Telegram и метки — без хоста."""
    b = _Box(_status())
    monkeypatch.setattr(svc, "status", lambda: b.status)
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: [])
    monkeypatch.setattr(svc, "tg_mark_ensure", lambda missing=None: 0)
    return b


def _dead(box) -> None:
    box.status = _status(egress_ok=False, egress_ms=None)


def _alive(box) -> None:
    box.status = _status()


def _armed(svc) -> str | None:
    return svc.db.get_state("gwst_armed_egress")


def test_an_undelivered_alarm_is_one_waiting_event_however_long_the_trouble_lasts(svc, box):
    _dead(box)
    for _ in range(8):
        assert svc.monitor_tick() == []
    alarms = eventkit.queued(svc, ev.evt_gateway_uplink_down)
    assert len(alarms) == 1, "тревога, которую такт повторяет, копится в очереди"
    assert _armed(svc) in (None, "0"), "«взведено» до доставки"


def test_the_delivery_arms_the_series_and_the_recovery_delivery_disarms_it(svc, box):
    _dead(box)
    svc.monitor_tick()
    svc.monitor_tick()
    (alarm,) = eventkit.queued(svc, ev.evt_gateway_uplink_down)
    eventkit.ack(svc, alarm)
    assert _armed(svc) == "1"
    svc.monitor_tick()
    assert eventkit.said(svc) == [], "взведённая тревога повторилась"
    _alive(box)
    svc.monitor_tick()
    assert eventkit.said(svc) == [], "отбой раньше серии"
    svc.monitor_tick()
    (back,) = eventkit.queued(svc, ev.evt_gateway_uplink_up)
    assert back.fields == {"host": back.fields["host"]} and back.fields["host"]
    assert _armed(svc) == "1", "снято до доставки отбоя"
    eventkit.ack(svc, back)
    assert _armed(svc) == "0"
    svc.monitor_tick()
    assert eventkit.said(svc) == [], "отбой повторился"


@pytest.mark.parametrize("outcome", ["failed_network", "failed_other"])
def test_an_alarm_that_did_not_reach_the_admin_leaves_the_series_unarmed(svc, box, outcome):
    """Канал не ответил — событие ждёт; адресату не доставить — снято, и следующий такт
    тревогу выпускает снова (как прежде её пересобирал следующий такт)."""
    _dead(box)
    svc.monitor_tick()
    svc.monitor_tick()
    (alarm,) = eventkit.queued(svc, ev.evt_gateway_uplink_down)
    eventkit.ack(svc, alarm, outcome)
    assert _armed(svc) in (None, "0")
    svc.monitor_tick()
    assert len(eventkit.queued(svc, ev.evt_gateway_uplink_down)) == 1


def test_without_a_bot_the_issue_itself_arms_and_disarms_the_series(svc, box):
    svc.agent.events.own_channel_by(lambda: False, eager=eventmail.NOBOT_EAGER)
    _dead(box)
    svc.monitor_tick()
    assert _armed(svc) in (None, "0")
    svc.monitor_tick()
    assert _armed(svc) == "1", "у шлюза без бота «взведено» не встало при выпуске"
    for _ in range(3):
        svc.monitor_tick()
    assert len(eventkit.queued(svc, ev.evt_gateway_uplink_down)) == 1, "тревога вышла второй раз"
    _alive(box)
    svc.monitor_tick()
    svc.monitor_tick()
    assert _armed(svc) == "0" and eventkit.said_names(svc) == [ev.evt_gateway_uplink_up], \
        "отбой вытесняет ждущую тревогу и снимает «взведено» при выпуске"
    _dead(box)
    svc.monitor_tick()
    svc.monitor_tick()
    assert eventkit.said_names(svc)[-1] == ev.evt_gateway_uplink_down, "вторая беда промолчала"


def test_the_gateway_load_is_its_own_event_with_a_whole_percent(svc, box, monkeypatch):
    box.status = _status(cpu=91.6)
    monkeypatch.setattr(settings, "get_int", lambda key, default=0: 1 if key == "app.monitoring.alert_streak"
                        else default)
    svc.monitor_tick()
    (high,) = eventkit.queued(svc, ev.evt_health_gateway_load_high)
    assert (high.variant, high.fields) == ("cpu", {"value": 92})
    assert not eventkit.queued(svc, ev.evt_health_resource_high), "нагрузка шлюза названа тревогой сервера"
    eventkit.ack(svc, high)
    assert svc.db.get_state("gwst_armed_cpu") == "1"


def test_the_link_series_stays_a_notification_with_its_sound_setting(svc, box, monkeypatch):
    box.status = _status(handshake_age=9999.0)
    real = settings.get_bool
    monkeypatch.setattr(settings, "get_bool", lambda key, default=False: False if key == "app.gateway.link_alert_loud"
                        else real(key, default))
    assert svc.monitor_tick() == []
    (note,) = svc.monitor_tick()
    assert note.kind == ev.evt_gateway_link_down and note.critical and not note.force_sound
    assert not eventkit.queued(svc, ev.evt_gateway_link_down), "серия линка ушла и в очередь"


def test_an_event_issued_in_a_tick_that_fails_later_is_rolled_back_with_the_counters(svc, box, monkeypatch):
    _dead(box)
    svc.monitor_tick()
    assert svc.db.get_state("gwst_hi_egress") == "1"
    real = settings.get_int

    def get_int(key, default=0):
        if key == "app.gateway.temp_alert_c":             # серия после выхода наружу
            raise RuntimeError("DUMMY")
        return real(key, default)
    monkeypatch.setattr(settings, "get_int", get_int)
    with pytest.raises(RuntimeError):
        svc.monitor_tick()
    assert eventkit.said(svc) == [] and svc.db.get_state("gwst_hi_egress") == "1"


def test_the_gateway_table_arms_by_the_event_and_ignores_a_stranger(svc, caplog):
    table = acks.gateway(svc.agent)
    assert set(table) == {"gw.streak_armed", "gw.streak_disarmed"}
    svc.agent.events.emit(ev.evt_gateway_plumbing_broken, "", {"checks": ["DUMMY"]})
    (row,) = eventkit.queued(svc)
    table["gw.streak_armed"](row)
    assert svc.db.get_state("gwst_armed_plumbing") == "1"
    stranger = dataclasses.replace(row, kind=ev.evt_gateway_tg_route_healed)
    caplog.set_level(logging.ERROR)
    table["gw.streak_disarmed"](stranger)                    # не серия: строка ошибки, не исключение
    assert svc.db.get_state("gwst_armed_plumbing") == "1" and caplog.records


def test_a_gateway_build_without_the_monitor_names_no_series_actions():
    assert acks.gateway(SimpleNamespace(mon=None)) == {}
