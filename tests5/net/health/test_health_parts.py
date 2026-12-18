"""Замечание при запуске: юниты частей (служба хоста, агент, бот) не включены на автозагрузку — обе роли.

Цена ошибки: после перезагрузки хоста часть не поднимается, и узнать об этом можно только перезагрузкой; один
юнит не проверен — молчание именно о нём; «не узнать» (systemd промолчал) принято за «выключен» — ложная тревога
на каждом старте; шлюз без своего бота (юнит бота выключен вместе с адаптером) получает жалобу на то, чего нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.health.starts import PARTS_AUTOSTART_RANK
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.unit.model import UnitState
from awgbot.proto.errors import HostRefusal
from tests5.kit import FakeHost

from . import _make

ON = UnitState("active", "enabled", "success")
STOPPED_OFF = UnitState("inactive", "disabled", "success")


def _host(**units: UnitState) -> FakeHost:
    """Юниты частей по коротким именам (`core`, `agent`, `bot`); не названные — работают и включены."""
    by = {f"awg-{k}.service": v for k, v in units.items()}
    host = FakeHost().answer("host.metrics", _make.metrics())
    return host.answer_with("unit.state", lambda name: by.get(name, ON))


def _parts(tmp_path, host: FakeHost, role: str = "server") -> list[dict[str, object]]:
    st = _make.health_stand(tmp_path, host=host, role=role)
    return [dict(r.data) for r in st.remarks() if r.code == "parts_autostart"]


@pytest.mark.parametrize("role", ["server", "gateway"])
@pytest.mark.parametrize("part", ["core", "agent"])
def test_a_part_that_always_runs_off_autostart_is_a_remark_on_both_roles(tmp_path, role, part):
    got = _parts(tmp_path, _host(**{part: UnitState("active", "disabled", "success")}), role)
    assert got == [{"units": f"awg-{part}", "states": "disabled"}]


def test_every_part_is_named_in_one_remark_in_order(tmp_path):
    host = _host(core=UnitState("active", "masked", "success"), agent=UnitState("active", "disabled", "success"),
                 bot=UnitState("active", "not-found", "success"))
    host.reset("host.metrics").answer("host.metrics", _make.metrics(data=(1000 * _make.MB, 950 * _make.MB)))
    st = _make.health_stand(tmp_path, host=host)
    said = st.remarks()
    assert [r.code for r in said] == ["parts_autostart", "disk_low"]
    got = said[0]
    assert got.data == {"units": "awg-core, awg-agent, awg-bot", "states": "masked, disabled, not-found"}
    assert got.rank == PARTS_AUTOSTART_RANK < said[1].rank


@pytest.mark.parametrize("file_state", ["enabled", "enabled-runtime", "static", "indirect", "alias"])
def test_parts_on_autostart_in_any_form_are_no_remark(tmp_path, file_state):
    state = UnitState("active", file_state, "success")                       # type: ignore[arg-type]
    assert _parts(tmp_path, _host(core=state, agent=state, bot=state)) == []


def test_unread_units_are_not_off(tmp_path):
    silent = UnitState("", "", "")
    assert _parts(tmp_path, _host(core=silent, agent=silent, bot=silent)) == []


def test_a_refused_read_skips_only_that_unit(tmp_path):
    def answer(name: str) -> UnitState:
        if name == "awg-core.service":
            raise HostRefused(HostRefusal(op="unit.state", code="failed", why="exit", detail="DUMMY"))
        return UnitState("active", "disabled", "success")
    host = FakeHost().answer("host.metrics", _make.metrics()).answer_with("unit.state", answer)
    assert _parts(tmp_path, host) == [{"units": "awg-agent, awg-bot", "states": "disabled, disabled"}]


def test_a_bot_switched_off_with_its_adapter_is_no_remark(tmp_path):
    """Нет своего бота — юнит бота остановлен и выключен: так и задумано, жаловаться не на что."""
    assert _parts(tmp_path, _host(bot=STOPPED_OFF)) == []


def test_a_running_bot_off_autostart_is_a_remark(tmp_path):
    got = _parts(tmp_path, _host(bot=UnitState("active", "disabled", "success")))
    assert got == [{"units": "awg-bot", "states": "disabled"}]


def test_all_three_parts_are_asked(tmp_path):
    host = _host()
    _parts(tmp_path, host)
    asked = [c["name"] for c in host.calls_of("unit.state")]
    assert sorted(asked) == ["awg-agent.service", "awg-bot.service", "awg-core.service"]


def test_gateway_checks_only_its_own_parts(tmp_path):
    host = _host(bot=UnitState("active", "disabled", "success"))
    assert _parts(tmp_path, host, "gateway") == []
    assert [c["name"] for c in host.calls_of("unit.state")] == ["awg-core.service", "awg-agent.service"]
