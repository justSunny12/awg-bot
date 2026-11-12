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


# ── автозагрузка своих юнитов: `unit.state` у службы хоста ──────────────────

def _show(core_inproc, unit, out):
    from awgbot.core.os.host import Done
    core_inproc.host.on(("systemctl", "show", unit), Done(0, out, ""))


@pytest.mark.parametrize("unit, asked", [("awg-bot", "awg-bot.service"), ("awg-quick@awg1", "awg-quick@awg1.service")])
@pytest.mark.parametrize("file_state", ["enabled", "disabled", "masked", "static"])
def test_the_autostart_word_comes_from_the_host_service(core_inproc, unit, asked, file_state):
    _show(core_inproc, asked, f"ActiveState=inactive\nUnitFileState={file_state}\nResult=success\n")
    assert preflight._unit_enabled(unit) == file_state
    assert core_inproc.calls == ["unit.state"]
    assert not [c for c in core_inproc.host.commands() if "is-enabled" in c], "автозагрузку спросили мимо реестра"


def test_a_unit_without_a_unit_file_is_not_found_as_systemctl_said(core_inproc):
    _show(core_inproc, "awg-quick@awg1.service", "ActiveState=inactive\nUnitFileState=\nResult=success\n")
    assert preflight._unit_enabled("awg-quick@awg1") == "not-found"


@pytest.mark.parametrize("refusal", ["unavailable", "busy", "timeout", "failed"])
def test_a_host_service_refusal_is_not_a_disabled_unit(monkeypatch, core_inproc, refusal):
    """Служба хоста не ответила на старте — «не узнать»: замечания нет."""
    from awgbot.proto.errors import ApiError
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg1")
    core_inproc.host.on(("systemctl", "show"), ApiError(refusal, {"cmd": "systemctl"}))
    assert preflight._unit_enabled("awg-bot") == ""
    assert preflight._host_autostart_warnings() == []


def test_the_quick_unit_is_only_read_by_the_host_service(core_inproc):
    """`awg-quick@<интерфейс>` у службы хоста — только на чтение: перезапуск отказан."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    with pytest.raises(RemoteError) as ei:
        coreclient.unit().restart("awg-quick@awg1.service")
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "readonly")
    with pytest.raises(RemoteError) as ei:
        coreclient.unit().state("awg-quick@../../x.service")
    assert ei.value.name == "invalid"


def test_the_guest_instance_asks_nobody_about_autostart(monkeypatch, core_inproc):
    """Гостевой экземпляр об автозагрузке юнитов хоста не спрашивает никого: службу хоста он
    не видит, systemd хоста ему закрыт, а юниты эти — не его; замечаний о них он не пишет."""
    import subprocess
    from awgbot.infra import coreclient
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "_stub", lambda module, api: pytest.fail(f"гость взял клиента core «{module}»"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("гость запустил программу"))
    assert preflight._unit_enabled("awg-bot") == ""
    assert preflight._host_autostart_warnings() == []
