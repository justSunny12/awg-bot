"""Ход набора на стенде двух ролей и модели хоста под него — по договору службы хоста: юнита обвязки нет —
параметров нет; удачная установка ставит поставленный выпуск и взводит сторож до отметки жизни нового процесса;
прежний выпуск шагом набора держится до фиксации или отката; откат без удержанного прежнего запускается и кончается
ничем; юнит установщика, который не запускается, — отказ после проверок. Главная администратора посреди хода —
эталон 4.2.0: шлюз сделал шаг и перезапущен на новом выпуске, шаг сервера впереди.

Цена ошибки: стенд, где модель хоста отдаёт параметры обвязки без юнита, отказ отката, которого служба хоста не
даёт, или «готово» без снятого сторожа, зелёный там, где служба хоста ответила бы иначе; строка хода на главной,
собранная подставленным состоянием набора, а не словами шлюза и сервера друг другу.
"""
from __future__ import annotations

import hashlib
import tempfile

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates._host.marks import GUARD, Marks
from awgbot.core.link.model import GwEnv
from awgbot.proto.types import Fd
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_updates as U
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.host_gw_update import Installer, archive
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, start, take
from tests5.bot.screens.kit.world import ADMIN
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


@pytest.mark.parametrize("spawn", [True, False])
def test_a_revert_without_a_held_release_starts_and_ends_at_once(tmp_path, spawn):
    """Служба хоста запускает юнит отката, не спрашивая о прежнем: без удержанного прежнего откат не отказывает и
    ничего не возвращает (установка не занята, выпуск тот же); отказ — только у юнита, который не запускается."""
    installer, host = Installer(tmp_path / "data", spawn=spawn), FakeHost()
    installer.attach(host)
    assert _update(host, "state").busy is False
    if spawn:
        _update(host, "revert")
    else:
        with pytest.raises(HostRefused) as refused:
            _update(host, "revert")
        assert (refused.value.refusal.code, refused.value.refusal.why) == ("failed", "spawn")
    assert (installer.busy, installer.reverts, installer.version) == (False, 0, VERSION)


# ── главная администратора посреди хода набора ──────────────────────────────────────────────────────────────
PI4 = "Pi4"                                    # второй шлюз эталонов: устройство администратора
RUN_MAIN = Shot("adm.main.upd_run", "admin", (start(""),), None, catalog.load("admin")["adm.main.upd_run"][0],
                me=ADMIN)
SHOTS = (RUN_MAIN,)                            # для потолка «эталон без сценария»


async def _mid_run(p: Pair, releases: U.Releases) -> None:
    """NASPi несёт трафик и в ходе: на связи, сделал шаг, перезапущен на новом выпуске и ответил «готово»; Pi4
    подключён после серии NASPi (резерв ещё проверяется) и с сервером не на связи — в ход не входит, а после шага
    NASPi сессий не начинает; сервер на прежнем выпуске — его шаг впереди. Люди — типичной установки с трафиком
    через шлюзы. Сессии закрыты."""
    w = p.server.world
    with p.sessions(U.RUN):
        await A.base(w)
        await A.routing(w)
        nas = await P.device(w, w.admin, A.ADM, A.GATEWAY)
        pi4 = await P.device(w, w.admin, A.ADM, PI4)
        nas_slot = await WP.join(p, 0, device=nas.id)
        await WP.alive(p)
        await WP.join(p, 1, device=pi4.id)
        await WP.alive(p, 1)
        P.poll(w)                              # первый опрос со слотами ставит таблицу учёта
        await A.crowd(w, rf=True)
        # «на связи» у сервера — сессия открыта и рукопожатие линка свежее: линк NASPi рукопожался к `NOW`
        # (keepalive), Pi4 молчит с последнего такта живости — в ход не входит
        p.wires[0].link.beat(p.now())
        slots = p.server.agent.api("slots")
        await WP.until("NASPi на связи с сервером", lambda: slots.channel(nas_slot).online)
        await U.fleet(p, releases, gateway=None)
        await U.staged(p)
    await U.installed(p)
    with p.sessions(U.RUN, gateways=(0,)):
        await U.answered(p, 0, "done")
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


async def test_the_admin_main_mid_run_is_what_he_saw(tmp_path, monkeypatch, sockdir):
    releases = U.Releases()
    async with pair(tmp_path, monkeypatch, sockdir, gateways=2, server_host=A.HOST, nets={"updates": releases},
                    gateway_nets={"updates": releases}) as p:
        await _mid_run(p, releases)
        block = await take(RUN_MAIN, p.server)
        installed = (p.gateway.agent.api("updates").installed().version,
                     p.server.agent.api("updates").installed().version)
    assert installed == (U.TARGET, VERSION)
    catalog.check("admin", {RUN_MAIN.id: block})
