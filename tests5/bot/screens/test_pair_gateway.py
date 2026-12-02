"""Панель шлюза на стенде двух ролей — эталоны 4.2.0, которым нужен сеанс канала с сервером: роль слота от
сервера, пометка шлюза, VPN-транзит документом сервера. Шлюз подключён сопряжением, сессии открыты во время
снимка, сводка здоровья — из фактов, которые монитор шлюза читает после подключения (конфиги от сервера).

Цена ошибки: администратор шлюза видит «несёт трафик», когда сервер его не назначил, или не видит, что шлюз в
боте сервера не подключён; панель, сверенная по подставленному слову сервера, зелёная там, где в работе сервер
сказал бы другое.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.slots import api as slots_api
from awgbot.core.fw.model import GwLocal
from awgbot.proto.types import Port
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_updates as U
from tests5.bot.screens.kit.agent import VERSION, ZONE
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.kit.shots import Shot, press, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.kit.host import core_api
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
    gw = p.gateways[at]
    g = gw.world
    if allow:
        await g.wire(g.admin, firewall_api.Api, "firewall", "allow_add", list(allow))
        await g.wire(g.admin, firewall_api.Api, "firewall", "enable")
    gw.agent.model.mark = mark
    W.at(w, TICK - timedelta(seconds=AGE))
    p.wires[at].beat(p.now())
    W.at(w, TICK)
    await W.measure(g)
    await g.wire(g.admin, mon_api.Api, "gw.mon", "refresh")
    W.at(w, NOW)
    return slot


def _shot(sid: str) -> Shot:
    return Shot(sid, "gateway", (press("gw:panel:"),), None, catalog.load("gateway")[sid][0], me=ADMIN,
                ready=(start(""),), zone=ZONE)


def _started(sid: str) -> Shot:
    """Панель шлюза первым сообщением `/start` — без шагов до ленты."""
    return Shot(sid, "gateway", (start(""),), None, catalog.load("gateway")[sid][0], me=ADMIN, zone=ZONE)


async def test_a_gateway_carrying_traffic_with_transit_is_what_the_admin_saw(tmp_path, monkeypatch, sockdir):
    shot = _shot("gw.panel.channel.active")
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            slot = await _panel(p, transit=True, carry=True)
            block = await take(shot, p.gateway)
        active = p.server.agent.api("routing").active()
    assert active.slot == slot
    catalog.check(shot.role, {shot.id: block})


async def test_an_unmarked_gateway_online_is_what_the_admin_saw(tmp_path, monkeypatch, sockdir, caplog):
    shot = _shot("gw.panel.unmarked.online")
    caplog.set_level(logging.INFO)
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            await _panel(p, mark="unmarked")
            block = await take(shot, p.gateway)
            server = p.gateway.agent.api("gw.channel").server()
    # сервер назвал роль, а панель её не говорит: шлюз, которого сервер не назначил, трафик не несёт
    assert server.role is not None
    catalog.check(shot.role, {shot.id: block})
    # до команды подключения конфига линка у шлюза нет: сессия канала молча ждёт, а не жалуется на конфиг
    loud = [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and r.pathname.endswith("gw/channel/client.py")]
    assert loud == []


async def test_a_standby_gateway_with_an_entry_filter_is_what_the_admin_saw(tmp_path, monkeypatch, sockdir):
    """Второй шлюз пары в резерве: трафик несёт первый (серия удачных тактов обоих), сервер назвал второму роль
    резерва; фильтр входа SSH включён его администратором над списком из двух адресов."""
    shot = _shot("gw.panel.channel.standby")
    async with pair(tmp_path, monkeypatch, sockdir, gateways=2, nets={"updates": Releases()}) as p:
        with p.sessions():
            slot = await _panel(p, carry=True, at=1, allow=("198.51.100.7", "203.0.113.0/24"))
            block = await take(shot, p.gateways[1])
        active = p.server.agent.api("routing").active()
        local = p.gateways[1].agent.model.local
    assert active.slot is not None and active.slot != slot
    assert local.ssh_filter is True and len(local.ssh_allow or ()) == 2
    catalog.check(shot.role, {shot.id: block})


async def _seen(p: Pair, at: int = 0) -> None:
    """Администратор писал боту шлюза `at` — отметка «диалог открыт» с этим ботом (его номер — из токена)."""
    g = p.gateways[at].world
    bot = p.gateways[at].bot.token.split(":", 1)[0]
    await g.wire(g.admin, identity_api.Api, "identity", "seen", "telegram", str(g.admin), "Admin", "",
                 f"telegram:{bot}")


UPDATING = (_shot("gw.panel.upd"), _started("gw.panel.start.update"))


@pytest.mark.parametrize("shot", UPDATING, ids=[s.id for s in UPDATING])
async def test_a_gateway_taking_the_server_update_command_is_what_the_admin_saw(shot, tmp_path, monkeypatch,
                                                                                sockdir):
    """Сервер нашёл новый выпуск, администратор начал ход набора, такт набора отдал команду шлюзу — шлюз её
    принял и проверяет; сессии канала закрыты до снимка. Ступень шлюз не ставит: долгая задача обновления на
    стенде не идёт, команда остаётся в проверках. Администратор шлюза уже писал его боту — уведомление о первом
    документе сервера дошло до снимка, а не ждёт его первого слова в ленте."""
    releases = U.Releases()
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": releases}) as p:
        with p.sessions():
            await _panel(p)
            await U.fleet(p, releases)
        await _seen(p)
        block = await take(shot, p.gateway)
        upd = p.gateway.agent.api("gw.upd").state()
        online = p.gateway.agent.api("gw.channel").state().online
    assert (upd.state, upd.target, upd.prev, online) == ("checking", U.TARGET, VERSION, False)
    catalog.check(shot.role, {shot.id: block})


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


SHOTS = (_shot("gw.panel.channel.active"), _shot("gw.panel.unmarked.online"),
         _shot("gw.panel.channel.standby"), *UPDATING)   # для потолка «эталон без сценария»
