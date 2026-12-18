"""Шлюз на стенде двух ролей: роль слота от сервера, пометка шлюза, VPN-транзит документом сервера,
команда обновления хода набора и её итог после перезапуска роли шлюза. Шлюз подключён сопряжением.
Сервер читает состояние через свой бот и канал конфигурации, монитор шлюза берёт факты с хоста.

Цена ошибки: сервер считает слот несущим трафик без назначения, теряет пометку шлюза или не узнаёт
исход обновления по своей команде.
"""
from __future__ import annotations

import hashlib
import logging
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates._host.marks import GUARD, Marks
from awgbot.agent.gw.join.model import INSTALL_RETRY_S
from awgbot.agent.health import api as health_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from awgbot.core.fw.model import GwLocal
from awgbot.core.link.model import GwEnv
from awgbot.proto.types import Fd, Port
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_updates as U
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.host_gw_update import Installer, archive
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.world_updates import Releases
from tests5.kit.host import FakeHost, core_api
from tests5.kit.neighbour import check_wire, methods_of

YEKT = ZoneInfo("Asia/Yekaterinburg")
NOW = datetime(2026, 9, 15, 12, 0, tzinfo=YEKT)          # «сейчас» эталонов 4.2.0
TICK = NOW - timedelta(minutes=2)                        # такт монитора шлюза 2 мин назад
AGE = 40                                                 # рукопожатие линка — за 40 с до такта
# подсеть за шлюзом от администратора сервера: только частная (публичную сервер отвергает), на панели её нет
LAN = "192.168.88.0/24"


async def _panel(p: Pair, *, transit: bool = False, carry: bool = False, mark: str = "confirmed",
                 at: int = 0, allow: tuple[str, ...] = ()) -> int:
    """Шлюзы пары подключены к серверу «awg-srv» по порядку с развёрнутым доступом через шлюзы; панель — шлюза
    `at`. `transit` — администратор сервера задал локальную подсеть шлюза и включил VPN-транзит (уезжает
    документом); `carry` — серия удачных тактов живости сервера; `mark` — пометка устройства у скрипта обвязки
    шлюза (факт хоста); `allow` — администратор шлюза внёс эти адреса в список входа SSH и включил фильтр. К такту
    `TICK` линк и аплинк шлюза рукопожались за `AGE` с, монитор шлюза замерил хост; часы — на `NOW`. Нужно
    `p.sessions()`. Ответ — слот шлюза `at`."""
    slot = await _joined(p, transit=transit, carry=carry, at=at, allow=allow)
    await _ticked(p, slot, mark=mark, at=at)
    return slot


async def _joined(p: Pair, *, transit: bool = False, carry: bool = False, at: int = 0,
                  allow: tuple[str, ...] = ()) -> int:
    """Первая половина `_panel`: шлюзы подключены, документ и фильтр — до такта монитора."""
    w = p.server.world
    await WA.base(w)
    await WA.routing(w)
    slot = 0
    for i in range(at + 1):
        slot = await WP.join(p, i)
    if transit:
        await w.wire(w.admin, slots_api.Api, "slots", "lan_nets", slot, LAN)
        await w.wire(w.admin, slots_api.Api, "slots", "lan_mode", slot, True)
        await WP.settled(p, at, slot)
    if carry:
        await WP.alive(p, uplink=True)
    if allow:
        await w.wire(w.admin, firewall_api.Api, "firewall", "allow_add", list(allow), to=slot)
        await w.wire(w.admin, firewall_api.Api, "firewall", "enable", to=slot)
    return slot


async def _ticked(p: Pair, slot: int, *, mark: str = "confirmed", at: int = 0) -> None:
    """Вторая половина `_panel`: к такту `TICK` линк и аплинк шлюза `at` рукопожались, монитор замерил хост."""
    w = p.server.world
    gw = p.gateways[at]
    gw.agent.model.mark = mark
    W.at(w, TICK - timedelta(seconds=AGE))
    p.wires[at].beat(p.now())
    W.at(w, TICK)
    await w.wire(w.admin, health_api.Api, "health", "measure", to=slot)
    await WP.tick(gw, "gw.mon.tick")
    await WP.tick(gw, "gw.mon.push")
    W.at(w, NOW)


async def test_a_gateway_carries_traffic_with_transit(tmp_path, monkeypatch, sockdir):
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            slot = await _panel(p, transit=True, carry=True)
            row = await p.server.world.wire(p.server.world.admin, slots_api.Api, "slots", "get", slot)
        active = p.server.agent.api("routing").active()
    assert active.slot == slot and row.lan_mode


async def test_an_unmarked_gateway_connects(tmp_path, monkeypatch, sockdir, caplog):
    caplog.set_level(logging.INFO)
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            slot = await _panel(p, mark="unmarked")
            server = p.gateway.agent.api("gw.channel").server()
            assert (await p.server.world.wire(p.server.world.admin, slots_api.Api, "slots", "channel", slot)).online
            await WP.until("снимок шлюза без пометки дошёл до сервера",
                           lambda: (snap := p.server.agent.api("slots").snapshot(slot)) is not None
                           and snap.mark_status == "unmarked")
    # сервер назвал роль слота после сопряжения
    assert server.role is not None
    # до команды подключения конфига линка у шлюза нет: сессия канала молча ждёт, а не жалуется на конфиг
    loud = [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and r.pathname.endswith("gw/channel/client.py")]
    assert loud == []


async def test_a_standby_gateway_accepts_entry_filter_from_server(tmp_path, monkeypatch, sockdir):
    """Второй шлюз пары в резерве: трафик несёт первый (серия удачных тактов обоих), сервер назвал второму роль
    резерва; фильтр входа SSH включён его администратором над списком из двух адресов."""
    async with pair(tmp_path, monkeypatch, sockdir, gateways=2, nets={"updates": Releases()}) as p:
        with p.sessions():
            slot = await _panel(p, carry=True, at=1, allow=("198.51.100.7", "203.0.113.0/24"))
            w = p.server.world
            found = await w.wire(w.admin, firewall_api.Api, "firewall", "filter", to=slot)
            assert found.enabled and len(found.allow) == 2
        active = p.server.agent.api("routing").active()
        local = p.gateways[1].agent.model.local
    assert active.slot is not None and active.slot != slot
    assert local.ssh_filter is True and len(local.ssh_allow or ()) == 2


async def test_a_gateway_taking_the_server_update_command_is_accepted(tmp_path, monkeypatch,
                                                                                sockdir):
    """Сервер нашёл новый выпуск, администратор начал ход набора, такт набора отдал команду шлюзу — шлюз её
    принял и проверяет; сессии канала закрыты после принятия. Ступень шлюз не ставит: долгая задача обновления на
    стенде не идёт, команда остаётся в проверках. Состояние команды проверяется также на сервере."""
    releases = U.Releases()
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": releases}) as p:
        with p.sessions():
            slot = await _panel(p)
            await U.fleet(p, releases)
            w = p.server.world
            row = await w.wire(w.admin, updates_api.Api, "updates", "gateway", slot)
            assert row is not None and row.step is not None and row.step.target.lstrip("v") == U.TARGET
        upd = p.gateway.agent.api("gw.upd").state()
        online = p.gateway.agent.api("gw.channel").state().online
    assert (upd.state, upd.target, upd.prev, online) == ("checking", U.TARGET, VERSION, False)


async def test_a_gateway_returns_to_its_version_after_a_silent_update(tmp_path, monkeypatch,
                                                                                         sockdir):
    """Шлюз принял команду хода, прошёл проверки и отдал ступень установщику; установщик перезапустил роль, новый
    процесс за окно сторожа не отметился, и сторож вернул прежнюю версию. Роль шлюза поднята заново над той же
    базой: по первому слову сервера в сессии команда доводится до «откатился молча», сервер получает ответ; монитор
    нового процесса замерил хост к такту. Сессии закрыты до снимка. Итог сервер видит в ходе набора."""
    releases = U.Releases()
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": releases},
                    gateway_nets={"updates": releases}) as p:
        with p.sessions(U.RUN):
            slot = await _joined(p)
            await U.fleet(p, releases, gateway=None)     # проверки идут сразу: ждём ступени, а не «проверяю»
            await U.staged(p)
        await U.rolled_back(p)
        with p.sessions(U.RUN):
            await U.answered(p)
            w = p.server.world
            row = await w.wire(w.admin, updates_api.Api, "updates", "gateway", slot)
            assert row is not None and row.step is not None and row.step.state == "rolled_back"
            await _ticked(p, slot)
        upd = p.gateway.agent.api("gw.upd").state()
        taken = list(p.installers[0].taken)
    assert (upd.state, upd.why, upd.target, upd.prev) == ("rolled_back", "silent", U.TARGET, VERSION)
    assert [v for v, _hold in taken] == [U.TARGET]


async def test_the_restarted_gateway_role_keeps_its_base_and_slot(tmp_path, monkeypatch, sockdir):
    """Перезапуск роли шлюза — тот же каталог и база: подключение к серверу, администратор из документа переживает
    его, новый процесс снова выходит на связь с сервером в той же роли слота."""
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            slot = await _panel(p)
        before = p.gateway.agent
        await p.restart(0)
        with p.sessions():
            await WP.until("шлюз после перезапуска на связи с сервером",
                           lambda: p.gateway.agent.api("gw.channel").state().online)
            role = p.gateway.agent.api("gw.channel").server().role
            admin = p.gateway.agent.api("identity").admin()
            assert admin is not None and admin.chat is not None
            assert admin.chat.subject == str(p.server.world.admin)
        after = p.gateway.agent
        version = p.server.agent.api("slots").channel(slot).version     # роль сервера отвечает, пока пара жива
    assert after is not before and before.stopped
    assert role is not None
    assert version == VERSION


def _update(installer: Installer, op: str, *args):
    """Операция установщика через подставную службу хоста; ответ — кодеком договора."""
    host = FakeHost()
    installer.attach(host)
    value = getattr(host.of("update", core_api("update")), op)(*args)
    check_wire("core", f"update.{op}", methods_of(core_api("update"))[op], result=value, check_result=True)
    return value


def test_the_installer_takes_only_the_archive_the_agent_vouched_for(tmp_path):
    """Установщик хоста: архив с суммой, которую назвал агент, принят (версия — из архива, без ключей подписи —
    `signed=False`), установка занята до итога; чужая сумма — отказ проверки, вторая поставка при занятом — отказ
    занятости. Итог сторожа — метка отката той формы, что читает агент, и сторож снят."""
    installer = Installer(tmp_path / "data")
    data = archive(U.TARGET)
    assert _update(installer, "state").busy is False
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        with pytest.raises(HostRefused) as wrong:
            _update(installer, "apply", Fd(f.fileno()), "", "", "0" * 64)
        got = _update(installer, "apply", Fd(f.fileno()), "", "7", hashlib.sha256(data).hexdigest())
        with pytest.raises(HostRefused) as busy:
            _update(installer, "apply", Fd(f.fileno()), "", "", hashlib.sha256(data).hexdigest())
    assert (wrong.value.refusal.code, wrong.value.refusal.why) == ("denied", "sha_mismatch")
    assert (busy.value.refusal.code, busy.value.refusal.why) == ("busy", "update")
    assert (got.version, got.signed) == (U.TARGET, False) and installer.taken == [(U.TARGET, "7")]
    assert _update(installer, "state").busy is True
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / GUARD).write_text("", encoding="utf-8")
    installer.rolled_back(VERSION, "2026-09-15T12:00:00+05:00")
    marks = Marks(tmp_path / "data")
    assert marks.rolled() == {"version": U.TARGET, "prev": VERSION, "at": "2026-09-15T12:00:00+05:00", "minutes": 10}
    assert not marks.guard_armed() and _update(installer, "state").busy is False


def _local(host: GatewayHost, op: str, *args):
    """Операция настроек фильтра входа через подставную службу хоста; ответ — кодеком договора."""
    value = getattr(host.fake().of("fw", core_api("fw")), op)(*args)
    check_wire("core", f"fw.{op}", methods_of(core_api("fw"))[op], result=value, check_result=True)
    return value


def test_the_entry_filter_settings_are_what_the_agent_wrote():
    """Модель `firewall.env` шлюза — как служба: правка пишет только названные поля, то же содержимое — «не
    изменилось»; порт, которого агент не записывал, — тот, что слушает sshd."""
    host = GatewayHost(ssh_port=2222)
    first = _local(host, "gw_local")
    assert (first.ssh_port, first.ssh_filter, first.ssh_allow) == (2222, False, ())
    assert _local(host, "gw_local_put", GwLocal(ssh_allow=("198.51.100.7",))) is True
    assert _local(host, "gw_local_put", GwLocal(ssh_filter=True)) is True
    assert _local(host, "gw_local_put", GwLocal(ssh_filter=True, ssh_allow=("198.51.100.7",))) is False
    got = _local(host, "gw_local")
    assert (got.ssh_port, got.ssh_filter, got.ssh_allow) == (2222, True, ("198.51.100.7",))
    assert _local(host, "gw_local_put", GwLocal(ssh_port=Port(22))) is True and _local(host, "gw_local").ssh_port == 22


def _env_put(host: GatewayHost, patch: GwEnv):
    value = host.fake().of("link", core_api("link")).gw_env_put(patch)
    check_wire("core", "link.gw_env_put", methods_of(core_api("link"))["gw_env_put"], result=value, check_result=True)
    return value


def test_the_binding_unit_is_absent_until_the_join_installs_it():
    """Юнита обвязки нет, пока сопряжение не поставило полную обвязку: параметры юнита переписать нечем — отказ
    той формы, что у службы хоста. Шлюз, подключённый до стенда, юнит уже имеет."""
    fresh = GatewayHost(joined=False)
    with pytest.raises(HostRefused) as absent:
        _env_put(fresh, GwEnv(lan_mode=True))
    found = absent.value.refusal
    assert (found.op, found.code, found.path, found.why) == ("link.gw_env_put", "invalid", "unit", "absent")
    fresh.join.gw_join_finish(None, GwEnv())
    assert _env_put(fresh, GwEnv(lan_mode=True)).changed is True
    assert _env_put(GatewayHost(), GwEnv(lan_mode=True)).changed is True


# ── документ до полной обвязки сопряжения ───────────────────────────────────
async def _keyed(p: Pair) -> tuple[int, object]:
    """Сопряжение до фазы `keyed`: код принят, сервер переключил сторону, шлюз закрепил постоянные ключи; такт
    полной обвязки мир ещё не звал. Ответ — слот и терминал шлюза."""
    w = p.server.world
    await WA.base(w)
    await WA.routing(w)
    slot = await WP.code(p)
    slots = p.server.agent.api("slots")
    await WP.until("сервер отдал шлюзу команду переключения ключей", lambda: slots.rekey_state(slot).stage == "going")
    await WP.commit_keys(p)
    term = p.gateway.agent.terminal()
    await WP.until("шлюз закрепил постоянные ключи", lambda: _phase(term) == "keyed")
    return slot, term


def _phase(term) -> str:
    got = term.progress()
    return "" if got is None else got.phase


async def _retried(p: Pair, slot: int) -> None:
    """Снимок шлюза в `keyed` ушёл серверу, сервер прислал документ и получил ответ «повтори»."""
    slots = p.server.agent.api("slots")
    await WP.tick(p.gateway, "gw.mon.tick")
    await WP.tick(p.gateway, "gw.mon.push")
    got = await WP.until("ответ шлюза на документ до обвязки", lambda: (lambda c: c if (c.retry or c.failed) else None)(
        slots.cfg(slot)))
    assert got.retry is True and got.failed == [], got


async def _done(p: Pair, slot: int, term) -> None:
    """После полной обвязки снимок возвращает документ, шлюз доводит сопряжение до конца; у сервера отказов нет."""
    await WP.until("полная обвязка встала", lambda: _phase(term) == "linked")
    await WP.tick(p.gateway, "gw.mon.tick")
    await WP.tick(p.gateway, "gw.mon.push")
    await WP.until("сопряжение на шлюзе дошло до конца", lambda: _phase(term) == "done")
    slots = p.server.agent.api("slots")
    await WP.until("заявок сопряжения у сервера нет", lambda: not slots.joins())
    env = p.gateway.agent.model.gw_env()
    lan, row = slots.lan(slot), slots.get(slot)
    admins = sorted(str(a) for a in p.server.agent.api("devices").admin_addresses())
    assert admins and sorted(str(a) for a in env.admin_ips) == admins, env
    assert [str(n) for n in env.lan_subnets] == [str(n) for n in lan.nets], env
    assert str(env.resolver or "") == (str(lan.resolver or "") if row.lan_mode else ""), env
    assert slots.cfg(slot).failed == []


async def test_a_document_before_the_plumbing_waits_for_it_and_the_pairing_ends(tmp_path, monkeypatch, sockdir):
    """Гонка проиграна: снимок шлюза в `keyed` раньше такта полной обвязки — документ сервера получает «повтори»
    (юнита ещё нет), а не окончательный отказ; после обвязки снимок возвращает документ, сопряжение доходит до конца."""
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            slot, term = await _keyed(p)
            await _retried(p, slot)
            assert p.gateway.agent.model.join.jobs == {}, "полная обвязка встала раньше такта"
            await WP.tick(p.gateway, "gw.join.finish")
            await _done(p, slot, term)


async def test_a_failed_plumbing_is_set_again_by_the_tick_and_after_a_restart(tmp_path, monkeypatch, sockdir):
    """Скрипт обвязки упал первый раз: шлюз остаётся в `keyed` с причиной, документ — «повтори»; через срок повтора
    такт ставит обвязку снова. Перезапуск роли шлюза в `keyed` доводит сопряжение без новой команды."""
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        p.gateway.agent.model.join.join_fails = 2
        with p.sessions():
            slot, term = await _keyed(p)
            await WP.tick(p.gateway, "gw.join.finish")
            got = term.progress()
            assert (got.phase, got.why) == ("keyed", "plumbing"), got
            await _retried(p, slot)
            p.clock.shift(seconds=INSTALL_RETRY_S + 1)
            await WP.tick(p.gateway, "gw.join.finish")
            assert term.progress().phase == "keyed" and len(p.gateway.agent.model.join.failed_jobs) == 2
        await p.restart(0)
        with p.sessions():
            term = p.gateway.agent.terminal()
            assert term.progress().phase == "keyed"
            await WP.tick(p.gateway, "gw.join.finish")
            await _done(p, slot, term)
