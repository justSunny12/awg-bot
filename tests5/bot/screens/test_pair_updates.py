"""Модели хоста шлюза для хода набора — по договору службы хоста: юнита обвязки нет — параметров нет; удачная
установка ставит поставленный выпуск и взводит сторож до отметки жизни нового процесса; прежний выпуск шагом
набора держится до фиксации или отката; юнит установщика, который не запускается, — отказ после проверок.

Цена ошибки: стенд, где модель хоста отдаёт параметры обвязки без юнита, откат без удержания или «готово» без
снятого сторожа, зелёный там, где служба хоста ответила бы иначе.
"""
from __future__ import annotations

import hashlib
import tempfile

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates._host.marks import GUARD, Marks
from awgbot.core.link.model import GwEnv
from awgbot.proto.types import Fd
from tests5.bot.screens.kit import world_updates as U
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.host_gw_update import Installer, archive
from tests5.kit.host import FakeHost, core_api
from tests5.kit.neighbour import check_wire, methods_of


# ── модели хоста по договору службы хоста ───────────────────────────────────────────────────────────────────
def _env(host: GatewayHost) -> GwEnv:
    value = host.fake().of("link", core_api("link")).gw_env()
    check_wire("core", "link.gw_env", methods_of(core_api("link"))["gw_env"], result=value, check_result=True)
    return value  # type: ignore[no-any-return]


def test_without_the_binding_unit_its_parameters_are_all_unset():
    """Юнита обвязки нет до полной обвязки сопряжения — параметров у службы хоста нет (всё не задано), а не
    прежние значения; шлюз, подключённый до стенда, отдаёт параметры своего юнита."""
    assert _env(GatewayHost(joined=False)) == GwEnv()
    joined = _env(GatewayHost())
    assert joined.client_subnet is not None and joined.link_if is not None


def _update(host: FakeHost, op: str, *args):
    value = getattr(host.of("update", core_api("update")), op)(*args)
    check_wire("core", f"update.{op}", methods_of(core_api("update"))[op], result=value, check_result=True)
    return value


def _apply(host: FakeHost, hold: str) -> None:
    data = archive(U.TARGET)
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        _update(host, "apply", Fd(f.fileno()), "", hold, hashlib.sha256(data).hexdigest())


@pytest.mark.parametrize("hold", ["7", ""])
def test_an_installed_step_arms_the_guard_and_holds_the_previous_release_only_for_a_fleet_step(tmp_path, hold):
    """Удачная установка: выпуск на хосте — поставленный, сторож взведён, отметка жизни его снимает; прежний
    выпуск держится только у шага набора — откат опирается на него и занимает установку, фиксация его снимает."""
    installer, host = Installer(tmp_path / "data"), FakeHost()
    installer.attach(host)
    _apply(host, hold)
    installer.installed()
    marks = Marks(tmp_path / "data")
    assert (installer.version, installer.busy, marks.guard_armed()) == (U.TARGET, False, True)
    _update(host, "alive")
    assert not marks.guard_armed() and not (tmp_path / "data" / GUARD).exists()
    assert _update(host, "revert_ready") is bool(hold)
    if hold:
        _update(host, "revert")
        assert installer.busy and installer.reverts == 1
    _update(host, "commit")
    assert _update(host, "revert_ready") is False


def test_an_installer_whose_unit_does_not_start_refuses_after_the_checks(tmp_path):
    """Юнит установщика не запускается — отказ `failed{spawn}` после проверок архива; установка не занята."""
    installer, host = Installer(tmp_path / "data", spawn=False), FakeHost()
    installer.attach(host)
    with pytest.raises(HostRefused) as spawn:
        _apply(host, "7")
    assert (spawn.value.refusal.code, spawn.value.refusal.why) == ("failed", "spawn")
    assert not installer.busy and installer.taken == []
