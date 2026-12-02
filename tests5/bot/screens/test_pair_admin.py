"""Главная администратора на стенде двух ролей — эталоны 4.2.0 с доступом через шлюзы: один шлюз «NASPi» подключён
сопряжением и несёт трафик (серия удачных тактов живости), трафик через шлюзы — из таблицы учёта модели хоста двумя
опросами вокруг прироста её счётчиков.

Цена ошибки: администратор видит «🟢 работает», когда трафик через шлюз не проходит, считает «на связи» шлюз вместо
людей, не видит, что учёт трафика через шлюзы встал, или видит месяц через шлюзы, собранный не из счётчиков ядра;
эталон, собранный записью «работает» и итога месяца мимо тактов, зелёный там, где в работе экран другой.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import api as routing_api
from awgbot.core.fw.model import ACCT_DN, ACCT_UP, AcctDevice
from awgbot.proto.types import Addr4, IfName, Net4
from awgbot.agent.traffic import api as traffic_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, start, take
from tests5.bot.screens.kit.host import ServerHost
from tests5.bot.screens.kit.world import ADMIN
from tests5.kit.host import core_api
from tests5.kit.neighbour import check_wire, methods_of

DAY = 86400
LINKS = (IfName("awgs1"),)
SUBNETS = (Net4("10.8.1.0/24"),)
D3, D4 = AcctDevice(id=3, addr=Addr4("10.8.1.3")), AcctDevice(id=4, addr=Addr4("10.8.1.4"))


@dataclass(frozen=True)
class Main:
    """Мир главной поверх `world_admin.carried`: `people`, `online`, `rf`, `resolver` — его; `uptime` — время с
    загрузки хоста; `off` — администратор выключил доступ после прироста; `broken` — последнее чтение учёта
    отказало; `unnamed` — Telegram не назвал бота (имя для ссылок неизвестно)."""
    people: bool = True
    online: bool = True
    rf: int = 0
    resolver: bool = True
    uptime: int = 3 * DAY
    off: bool = False
    broken: bool = False
    unnamed: bool = False


async def _world(p: Pair, m: Main) -> None:
    w = p.server.world
    await A.carried(p, people=m.people, online=m.online, rf=m.rf, resolver=m.resolver)
    if m.off:
        await w.wire(w.admin, routing_api.Api, "routing", "enabled_put", False)
    if m.broken:
        w.agent.model.acct.broken = True
        P.poll(w)
    await A.finish(w, uptime=m.uptime)
    # администратор подключал шлюз из этого бота — диалог с ним открыт: уведомления сопряжения и людей доходят
    # до снимка, а не ждут его первого слова в ленте
    await W.seen(w, w.admin, "Admin")
    if m.unnamed:
        port = p.server.bot.port
        port.named(dataclasses.replace(port.identity(), username="", name="", ok=False, why="unreachable"))


def _shot(sid: str, steps=(start(""),), **kw) -> Shot:
    return Shot(sid, "admin", steps, None, catalog.load("admin")[sid][0], me=ADMIN, **kw)


CASES: tuple[tuple[Shot, Main], ...] = (
    (_shot("adm.main"), Main()),
    (_shot("adm.main.zone_utc", zone="Etc/UTC"), Main()),
    (_shot("adm.main.refresh", (press("m:refresh"),), ready=(start(""),)), Main()),
    (_shot("adm.main.refresh.link", (start("refresh"),)), Main()),
    (_shot("adm.main.menu", (press("m:main"),), ready=(start(""),)), Main()),
    (_shot("adm.main.nobody_online"), Main(online=False, uptime=12 * DAY + 4 * 3600)),
    (_shot("adm.main.no_username"), Main(unnamed=True)),
    (_shot("adm.main.rf_kept"), Main(off=True)),
    (_shot("adm.main.rf_broken"), Main(broken=True)),
    (_shot("adm.main.rf_only"), Main(people=False, rf=P.G)),
    (_shot("adm.main.rt_off"), Main(resolver=False)),
    (_shot("adm.main.quiet"), Main(people=False)),
)
SHOTS = tuple(c[0] for c in CASES)             # для потолка «эталон без сценария»


async def _take(tmp_path, monkeypatch, sockdir, shot: Shot, m: Main) -> tuple[str, Pair]:
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": WP.Releases()}) as p:
        with p.sessions():
            await _world(p, m)
            block = await take(shot, p.server)
    return block, p


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_admin_main_with_one_gateway_is_what_he_saw(case, tmp_path, monkeypatch, sockdir):
    shot, m = case
    block, _p = await _take(tmp_path, monkeypatch, sockdir, shot, m)
    catalog.check(shot.role, {shot.id: block})


async def test_the_month_through_gateways_is_counted_from_the_kernel_counters(tmp_path, monkeypatch, sockdir):
    """Месяц через шлюзы — сумма приростов счётчиков таблицы учёта между опросами по направлениям; прирост без
    устройства состава — вне профилей."""
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": WP.Releases()}) as p:
        with p.sessions():
            w = p.server.world
            acct = w.agent.model.acct
            await A.carried(p, people=False, rf=P.G)
            before = await w.wire(w.admin, traffic_api.Api, "traffic", "month_total")
            acct.grow(P.G // 4, P.G // 4)
            P.poll(w)
            after = await w.wire(w.admin, traffic_api.Api, "traffic", "month_total")
    assert (before.rf_server.rx, before.rf_server.tx, before.rf_outside) == (P.G, 0, P.G)
    assert (after.rf_server.rx - before.rf_server.rx, after.rf_server.tx) == (P.G // 4, P.G // 4)


async def test_the_gateway_device_is_not_online_while_its_uplink_is_silent(tmp_path, monkeypatch, sockdir):
    """Устройство шлюза в счёт «на связи» не идёт: его аплинк рукопожался при подключении и молчит со дня
    подключения; люди без свежих рукопожатий — на связи никого, хотя доступ через этот шлюз работает."""
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": WP.Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await A.carried(p, online=False)
            online = await w.wire(w.admin, traffic_api.Api, "traffic", "online")
            polled = w.inner("traffic").poll()
            subject = await w.wire(w.admin, routing_api.Api, "routing", "subject", A.ADM)
    assert online == [] and polled.online == 0
    assert subject.state == "up"


def _fw(host: ServerHost, op: str, *args):
    """Операция таблицы учёта через подставную службу хоста; ответ — кодеком договора."""
    value = getattr(host.fake().of("fw", core_api("fw")), op)(*args)
    check_wire("core", f"fw.{op}", methods_of(core_api("fw"))[op], result=value, check_result=True)
    return value


def test_the_accounting_table_is_what_the_agent_put_and_the_kernel_counted():
    """Модель таблицы учёта — как служба: до постановки и без линков таблицы нет; тот же состав в другом порядке —
    без изменений; правка состава показаний не обнуляет и таблицу не пересоздаёт; ушедшее устройство уносит свои
    счётчики; отказ чтения — отказом службы."""
    host = ServerHost()
    assert _fw(host, "acct_get") is None
    assert _fw(host, "acct_put", (), SUBNETS, (D3,)) is False and _fw(host, "acct_get") is None
    assert _fw(host, "acct_put", LINKS, SUBNETS, (D3, D4)) is True
    assert _fw(host, "acct_put", LINKS, SUBNETS, (D4, D3)) is False
    host.acct.grow(100, 50, 3)
    first = _fw(host, "acct_get")
    assert (first.counters[ACCT_UP], first.counters[ACCT_DN], first.counters["d3_up"]) == (100, 50, 100)
    assert first.up == {"10.8.1.3": "d3_up", "10.8.1.4": "d4_up"}
    assert _fw(host, "acct_put", LINKS, SUBNETS, (D4,)) is True
    after = _fw(host, "acct_get")
    assert after.handle == first.handle and after.counters[ACCT_UP] == 100 and "d3_up" not in after.counters
    host.acct.broken = True
    with pytest.raises(HostRefused) as got:
        _fw(host, "acct_get")
    assert got.value.refusal.code == "failed"
