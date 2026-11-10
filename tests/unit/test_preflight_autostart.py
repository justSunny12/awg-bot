"""Preflight: автозагрузка awg-интерфейса в host-режиме и мусорные юниты."""
from __future__ import annotations

import pytest

import awgbot.common.config as config
from awgbot.runtime import preflight


def _fake_units(states):
    states = {"awg-bot": "enabled", **states}
    return lambda unit: states.get(unit, "not-found")


def test_disabled_awg_quick_unit_is_reported(monkeypatch):
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg1")
    monkeypatch.setattr(preflight, "_unit_enabled", _fake_units({"awg-quick@awg1": "disabled"}))
    warns = preflight._host_autostart_warnings()
    assert len(warns) == 1 and "systemctl enable awg-quick@awg1" in warns[0]


def test_enabled_unit_and_no_stale_units_is_quiet(monkeypatch):
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg1")
    monkeypatch.setattr(preflight, "_unit_enabled", _fake_units({"awg-quick@awg1": "enabled"}))
    assert preflight._host_autostart_warnings() == []


def test_disabled_bot_unit_is_reported_for_both_roles(monkeypatch):
    monkeypatch.setattr(preflight, "_unit_enabled",
                        lambda unit: "disabled" if unit == "awg-bot" else "enabled")
    assert any("systemctl enable awg-bot" in w for w in preflight._service_autostart_warning())
    assert any("awg-bot" in w for w in preflight._host_autostart_warnings())


# ── автозапуск обвязки шлюза: `unit.state` у core ────────────────────────────
_GW_WARN = "автозапуск обвязки"


def _gw_warns(monkeypatch):
    monkeypatch.setattr(preflight, "_service_autostart_warning", lambda: [])
    return [w for w in preflight.collect_warnings_gateway() if _GW_WARN in w]


def _gw_show(core_inproc, file_state):
    from awgbot.core.os.host import Done
    core_inproc.host.on(("systemctl", "show", config.GW_UNIT),
                        Done(0, f"ActiveState=active\nUnitFileState={file_state}\nResult=success\n", ""))


def test_enabled_gateway_unit_is_quiet(monkeypatch, core_inproc):
    _gw_show(core_inproc, "enabled")
    assert _gw_warns(monkeypatch) == []
    assert "unit.state" in core_inproc.calls


@pytest.mark.parametrize("file_state", ["disabled", "masked"])
def test_disabled_gateway_unit_is_reported(monkeypatch, core_inproc, file_state):
    _gw_show(core_inproc, file_state)
    warns = _gw_warns(monkeypatch)
    assert len(warns) == 1 and config.GW_UNIT in warns[0], warns


@pytest.mark.parametrize("refusal", ["unavailable", "busy", "timeout"])
def test_a_core_refusal_is_not_a_disabled_gateway_unit(monkeypatch, core_inproc, refusal):
    """Отказ core (на старте он может ещё не отвечать) или молчание systemd —
    «не узнать»: замечания «автозапуск выключен» без факта нет."""
    from awgbot.proto.errors import ApiError
    assert _gw_warns(monkeypatch) == [], "systemd промолчал (подставной хост без ответа)"
    core_inproc.host.on(("systemctl", "show", config.GW_UNIT), ApiError(refusal, {"cmd": "systemctl"}))
    assert _gw_warns(monkeypatch) == []


def test_the_guest_instance_does_not_ask_core_about_the_gateway_unit(monkeypatch, core_inproc):
    from awgbot.infra import coreclient
    _gw_show(core_inproc, "disabled")
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "_stub", lambda module, api: pytest.fail(f"гость взял клиента core «{module}»"))
    assert preflight._gw_unit_enabled() == ""
    assert core_inproc.calls == []
