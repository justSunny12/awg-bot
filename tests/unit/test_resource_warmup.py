"""Прогрев мониторинга ресурсов: первый замер CPU процесса (короткая проба во
время его же старта) в счёт тревог не идёт — ни у сервера AWG
(services.check_resource_alerts), ни у шлюза (monitor._tick_alerts).

Цена ошибки: проба в четверть секунды посреди старта бывает ложно высокой; при
частых перезапусках из одних таких замеров складывались «⚠️ Высокая загрузка» и
следом «✅ CPU вернулся в норму» — шум без нагрузки. Обратная ошибка —
прогрев, застрявший навсегда (нет /proc/stat, подменённый замер), — тревоги
хоста не приходят вовсе.
"""
from __future__ import annotations

import inspect
import types

import pytest

from awgbot.common import settings
from awgbot.domain.gateway.base import GwStatus
from awgbot.infra import hostmetrics as hm
from awgbot.proto import events as ev
from tests import eventkit
from awgbot.domain.gateway.agentports_host import module

pytestmark = pytest.mark.unit


class _Stat:
    def __init__(self, lines):
        self._lines = iter(lines)

    def __call__(self):
        line = next(self._lines)
        if line is None:
            return None
        vals = [int(x) for x in line.split()]
        return sum(vals) - vals[3], sum(vals)


def test_the_first_reading_of_the_process_is_the_warmup_and_the_next_is_not(monkeypatch):
    monkeypatch.setattr(hm, "_last_cpu_stat", None)
    monkeypatch.setattr(hm.time, "sleep", lambda s: None)
    monkeypatch.setattr(hm, "_read_proc_stat", _Stat(["10 0 10 80", "90 0 10 100", "100 0 20 180"]))
    assert hm.read_cpu() == (80.0, True), "проба первого вызова — прогрев"
    assert hm.cpu_warmup() is True
    assert hm.read_cpu() == (20.0, False), "замер к прошлому чтению — уже настоящий"
    assert hm.cpu_warmup() is False


def test_no_reading_is_no_warmup(monkeypatch):
    """Нет /proc/stat — значения нет, и прогрева нет: иначе тревоги RAM и диска
    молчали бы на таком хосте всегда."""
    monkeypatch.setattr(hm, "_last_cpu_stat", None)
    monkeypatch.setattr(hm, "_read_proc_stat", _Stat([None, None]))
    assert hm.read_cpu() == (None, False) and hm.cpu_warmup() is False


def test_a_replaced_reader_gives_no_warmup(monkeypatch):
    """Отметка — этого вызова: подменённый замер (тесты, панель) прошлой пробы не наследует."""
    monkeypatch.setattr(hm, "_cpu_probe", True)
    monkeypatch.setattr(hm, "read_cpu_percent", lambda: 91.0)
    assert hm.read_cpu() == (91.0, False)
    assert hm.collect()["cpu"] == 91.0 and hm.cpu_warmup() is False


def test_the_snapshot_for_the_panel_and_the_channel_keeps_its_keys(monkeypatch):
    monkeypatch.setattr(hm, "_last_cpu_stat", None)
    monkeypatch.setattr(hm.time, "sleep", lambda s: None)
    monkeypatch.setattr(hm, "_read_proc_stat", _Stat(["10 0 10 80", "90 0 10 100"]))
    snap = hm.collect()
    assert "warmup" not in snap and hm.cpu_warmup() is True


# ── шлюз ────────────────────────────────────────────────────────────────────

class _Db(dict):
    """Ключи состояния словарём: серии, которые монитор выпускает событиями, считает сам модуль."""

    def get_state(self, key):
        return self.get(key)

    def set_state(self, key, value):
        self[key] = value


def _gw_tick(warmup: bool | None) -> list[str]:
    """Ключи стриков одного такта шлюза (по счётчику в состоянии; прежний шаг серии — на
    случай, если такт его позовёт); прогрев — отметка снимка этого такта."""
    keys: list[str] = []
    db = _Db()
    stub = types.SimpleNamespace(
        link_ok=lambda st: True, _rf_note=lambda text: text, db=db,
        _streak_alert=lambda key, bad, streak, on, off, loud=True, critical=True: keys.append(key) or [])
    if warmup is not None:
        stub.__dict__["_cpu_warmup"] = warmup
    st = GwStatus(link_up=True, handshake_age=1.0, cpu=99.0, ram=99.0, disk=99.0, temp=50.0)
    module(stub, 'mon').tick_alerts(st, 5)
    assert "_cpu_warmup" not in stub.__dict__, "отметка прогрева пережила свой такт"
    return keys + [k.removeprefix("gwst_hi_") for k in db if k.startswith("gwst_hi_")]


def test_the_gateway_warmup_tick_counts_no_host_resource():
    assert not {"cpu", "ram", "disk"} & set(_gw_tick(True))
    assert {"link", "egress", "temp"} <= set(_gw_tick(True)), "прогрев — только про ресурсы хоста"
    assert {"cpu", "ram", "disk"} <= set(_gw_tick(False))
    assert {"cpu", "ram", "disk"} <= set(_gw_tick(None)), "снимка с отметкой не было — считаем как прежде"


def test_the_gateway_status_takes_the_warmup_of_its_own_reading():
    from awgbot.agent.gw.mon import _status                 # тело status — у модуля монитора шлюза
    src = inspect.getsource(_status.status)                 # снимок такта (snapshot) зовёт status
    assert 'st.cpu, warmup = facts.read_cpu()\n    mem.put("_cpu_warmup", warmup)' in src


# ── сервер AWG ──────────────────────────────────────────────────────────────

def test_the_server_warmup_tick_moves_no_counter(services):
    hi = {"cpu": 99, "ram": 99, "disk": 99}
    streak = settings.get_int("app.monitoring.alert_streak", 5)
    for _ in range(streak + 3):
        assert services.check_resource_alerts(dict(hi), warmup=True) == []
    assert all(services.db.get_state(f"res_hi_{k}") in (None, "0") for k in ("cpu", "ram", "disk"))
    assert eventkit.queued(services) == []
    # после прогрева — счёт с нуля: тревога ровно на streak-м замере
    fired = []
    for _ in range(streak):
        assert services.check_resource_alerts(dict(hi)) == []
        fired.append(len(eventkit.queued(services, ev.evt_health_resource_high)))
    assert fired == [0] * (streak - 1) + [3]


def test_the_server_monitor_passes_the_warmup_of_its_reading():
    from awgbot.runtime.scheduler import client
    src = inspect.getsource(client)
    assert "services.check_resource_alerts(snap, warmup=hostmetrics.cpu_warmup())" in src
