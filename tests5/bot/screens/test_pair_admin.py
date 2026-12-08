"""Главная администратора на стенде двух ролей — эталоны 4.2.0 с доступом через шлюзы: шлюз «NASPi» (и резервный
«Pi4») подключены сопряжением, «работает» и «не отвечает» — по окну замеров тактов живости над проводами линков
(падение шлюза — перерезанный провод), трафик через шлюзы — из таблицы учёта модели хоста двумя опросами вокруг
прироста её счётчиков.

Цена ошибки: администратор видит «🟢 работает», когда трафик через шлюз не проходит, считает «на связи» шлюз вместо
людей (а аплинк шлюза держится keepalive и бьётся всегда), не видит, что учёт трафика через шлюзы встал, или видит месяц через шлюзы, собранный не из счётчиков ядра;
не видит, что резерв молчит или что трафик уже несёт другой шлюз; эталон, собранный записью «работает» и итога
месяца мимо тактов, зелёный там, где в работе экран другой.
"""
from __future__ import annotations

import base64
import dataclasses
import math
from dataclasses import dataclass

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import api as migration_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import FAILOVER, MIN_AVAIL, WINDOW
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots import api as slots_api
from awgbot.core.fw.model import ACCT_DN, ACCT_UP, AcctDevice
from awgbot.core.iface.model import Peer
from awgbot.proto.types import Addr4, IfName, Net4, WgKey, WgPriv
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit import world_profiles as WPF
from tests5.bot.screens.kit.world_updates import TARGET, Releases
from tests5.bot.screens.kit.shots import Shot, press, start, take
from tests5.bot.screens.kit.host import ServerHost
from tests5.bot.screens.kit.host_ifaces import FREE_PORT
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.test_profile_card import KS_CARD, _paired, _take_paired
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
    отказало; `unnamed` — Telegram не назвал бота (имя для ссылок неизвестно); `moving` — идёт переезд профилей
    (`world_admin.migration`); `update` — на GitHub вышел `TARGET`, администратор проверил обновления."""
    people: bool = True
    online: bool = True
    rf: int = 0
    resolver: bool = True
    uptime: int = 3 * DAY
    off: bool = False
    broken: bool = False
    unnamed: bool = False
    moving: bool = False
    update: bool = False


async def _world(p: Pair, m: Main, releases: Releases) -> None:
    w = p.server.world
    await A.carried(p, people=m.people, online=m.online, rf=m.rf, resolver=m.resolver)
    if m.moving:
        await A.migration(w)
    if m.update:
        releases.publish(VERSION, TARGET)          # рядом — выпуск установленной сборки: без него цели не ищут
        await w.wire(w.admin, updates_api.Api, "updates", "check")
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
    (_shot("adm.main.migration"), Main(moving=True)),
    (_shot("adm.main.update"), Main(moving=True, update=True)),
)


async def _take(tmp_path, monkeypatch, sockdir, shot: Shot, m: Main) -> tuple[str, Pair]:
    releases = Releases()
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": releases}) as p:
        with p.sessions():
            await _world(p, m, releases)
            block = await take(shot, p.server)
    return block, p


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_admin_main_with_one_gateway_is_what_he_saw(case, tmp_path, monkeypatch, sockdir):
    shot, m = case
    block, _p = await _take(tmp_path, monkeypatch, sockdir, shot, m)
    catalog.check(shot.role, {shot.id: block})


# ── шлюзы на главной: несущий и резерв по окну замеров живости ─────────────────────────────────────────────────
PI4 = "Pi4"                                    # второй шлюз эталонов: устройство администратора
# неудач в окне замеров, после которых слот «не отвечает», — по умолчаниям автомата: окно 10, порог 50 %
FAIL = math.ceil(WINDOW.default * (100 - MIN_AVAIL.default) / 100)


@dataclass(frozen=True)
class Gws:
    """Мир главной со шлюзами поверх людей `crowd`: «NASPi» — слот 1, «Pi4» (`second`) — слот 2. `late` — Pi4
    подключён после серии NASPi и прошёл один такт (серии у него ещё нет); `label` — подпись NASPi; `fall` — шлюзы
    пары (0 — NASPi, 1 — Pi4), чьи линки перерезаны на `FAIL` тактов; `failover` — автопереключение; `awg_down` —
    интерфейс AWG сервера опущен к замеру; `active` — слот, который несёт трафик к снимку."""
    second: bool = True
    late: bool = False
    label: str = ""
    fall: tuple[int, ...] = ()
    failover: bool = True
    awg_down: bool = False
    active: int = 1


async def _gws(p: Pair, g: Gws) -> None:
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    if not g.failover:
        await w.wire(w.admin, settings_api.Api, "settings", "set", FAILOVER.key, "false")
    nas = await P.device(w, w.admin, A.ADM, A.GATEWAY)
    pi4 = await P.device(w, w.admin, A.ADM, PI4) if g.second else None
    first = await WP.join(p, 0, device=nas.id)
    if g.label:
        await w.wire(w.admin, slots_api.Api, "slots", "label", first, g.label)
    if pi4 is not None and not g.late:
        await WP.join(p, 1, device=pi4.id)
    await WP.alive(p)
    if pi4 is not None and g.late:
        await WP.join(p, 1, device=pi4.id)
        await WP.alive(p, 1)
    if g.fall:
        await WP.fall(p, g.fall, FAIL)
    P.poll(w)                                  # первый опрос со слотами ставит таблицу учёта
    await A.crowd(w, rf=True)
    w.agent.model.up = not g.awg_down
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


GWS: tuple[tuple[Shot, Gws], ...] = (
    (_shot("adm.main.gw"), Gws()),
    (_shot("adm.main.gw.label"), Gws(second=False, label="офис")),
    (_shot("adm.main.gw.checking"), Gws(late=True)),
    (_shot("adm.main.gw.standby_dead"), Gws(fall=(1,))),
    (_shot("adm.main.gw.both_down"), Gws(fall=(0, 1))),
    # автопереключение выключено: иначе автомат сам унёс бы трафик на живой резерв
    (_shot("adm.main.gw.down.standby_alive"), Gws(fall=(0,), failover=False)),
    # несущий упал, автомат переключил на живой резерв; окно замеров прежнего несущего — с чистого листа
    (_shot("adm.main.gw.slot2"), Gws(fall=(0,), active=2)),
    (_shot("adm.main.down"), Gws(second=False, fall=(0,), awg_down=True)),
)


async def _card_moving(p: Pair) -> None:
    """Карточка Ксюши в переезде: типичная установка со шлюзом, ноутбук рукопожался сутки назад — недавно
    активен, но не на связи; телефон переехал."""
    await WPF.carried_late(p)
    await A.migration(p.server.world, live=("Ноутбук",))


CARDS = (_paired("adm.cl.migration", KS_CARD, _card_moving),)
SHOTS = tuple(c[0] for c in CASES + GWS + CARDS)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("case", GWS, ids=[c[0].id for c in GWS])
async def test_the_admin_main_with_gateways_is_what_he_saw(case, tmp_path, monkeypatch, sockdir):
    shot, g = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    gateways=2 if g.second else 1, nets={"updates": Releases()}) as p:
        with p.sessions():
            await _gws(p, g)
            block = await take(shot, p.server)
        active = p.server.agent.api("routing").active()
    assert active.slot == g.active
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", CARDS, ids=[c[0].id for c in CARDS])
async def test_the_card_during_the_move_is_what_the_admin_saw(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    block = await _take_paired(tmp_path, monkeypatch, sockdir, shot, world)
    catalog.check(shot.role, {shot.id: block})


async def test_a_silent_standby_is_not_answering_only_after_the_window_fills_with_failures(
        tmp_path, monkeypatch, sockdir):
    """Резерв с перерезанным линком «не отвечает» с `FAIL`-й неудачи окна, не раньше: до неё — без серии, но и без
    приговора; несущий и доступ при этом не меняются."""
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, gateways=2,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await A.base(w)
            await A.routing(w)
            for i, name in enumerate((A.GATEWAY, PI4)):
                await WP.join(p, i, device=(await P.device(w, w.admin, A.ADM, name)).id)
            await WP.alive(p)
            routing = p.server.agent.api("routing")
            alive = routing.slot(2).standing
            await WP.fall(p, (1,), FAIL - 1)
            before = routing.slot(2).standing
            await WP.alive(p, 1)
            after = routing.slot(2).standing
            subject = await w.wire(w.admin, routing_api.Api, "routing", "subject", A.ADM)
            active = routing.active().slot
    assert (alive, before, after) == ("alive", "unknown", "unavailable")
    assert active == 1 and subject.state == "up"


async def test_the_month_through_gateways_is_counted_from_the_kernel_counters(tmp_path, monkeypatch, sockdir):
    """Месяц через шлюзы — сумма приростов счётчиков таблицы учёта между опросами по направлениям; прирост без
    устройства состава — вне профилей."""
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": Releases()}) as p:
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


async def test_the_gateway_device_is_not_online_while_its_uplink_beats(tmp_path, monkeypatch, sockdir):
    """Устройство шлюза в счёт «на связи» не идёт: его аплинк бьётся на каждом такте, но это не человек; люди без
    свежих рукопожатий — на связи никого, а шлюз на связи виден среди шлюзов."""
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await A.carried(p, online=False)
            await WP.alive(p, uplink=True)
            P.poll(w)
            online = await w.wire(w.admin, traffic_api.Api, "traffic", "online")
            gateways = await w.wire(w.admin, traffic_api.Api, "traffic", "of_gateways")
            subject = await w.wire(w.admin, routing_api.Api, "routing", "subject", A.ADM)
    assert online == []
    assert [g.online for g in gateways] == [True], "аплинк шлюза не бился — проверка ничего не проверяет"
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


# ── переезд профилей: второй интерфейс и двойники над моделью хоста ──────────────────────────────────────────────
def _core(host: ServerHost, module: str, op: str, *args):
    """Операция службы хоста через подставную службу; ответ — кодеком договора."""
    value = getattr(host.fake().of(module, core_api(module)), op)(*args)
    check_wire("core", f"{module}.{op}", methods_of(core_api(module))[op], result=value, check_result=True)
    return value


def _dummy(n: int) -> str:
    """Заглушка формы ключа (base64 от 32 байт), не секрет."""
    return base64.b64encode(bytes([n]) * 32).decode()


def test_the_second_interface_rises_by_a_job_and_keeps_its_own_peers():
    """Второй интерфейс заводится заданием подъёма: исход — «создан», порт — итогом задания, идущих заданий нет,
    юнит активен; дальше он виден списком интерфейсов и конфигов, а пиры, адреса и рукопожатие — свои, отдельно
    от основного."""
    host = ServerHost()
    started = _core(host, "iface", "define", IfName("awg1"), "10.8.2", None)
    job = _core(host, "job", "wait", started.job, 30)
    assert (job.kind, job.ran.end, job.ran.how) == ("ifdefine", "ok", "created")
    made = _core(host, "iface", "define_result", started.job)
    assert (made.created, made.port) == (True, FREE_PORT)
    assert _core(host, "job", "running") == () and _core(host, "unit", "iface_state", IfName("awg1")).active == "active"
    assert _core(host, "host", "awg_gen").target is None
    assert [(str(h.name), h.port) for h in _core(host, "iface", "heads")] == [("awg0", 51820), ("awg1", FREE_PORT)]
    peer = Peer(pub=WgKey(_dummy(40)), psk=WgPriv(_dummy(41)), ips=(Net4("10.8.2.2/32"),))
    assert _core(host, "iface", "peer_put", IfName("awg1"), peer) is True
    host.peer_of("10.8.2.2").handshake = 1_000
    assert _core(host, "iface", "allowed", IfName("awg1")) == ("10.8.2.2/32",)
    assert [p.handshake for p in _core(host, "iface", "show", IfName("awg1"))] == [1_000]
    assert _core(host, "iface", "show", IfName("awg0")) == ()
    assert _core(host, "iface", "params", IfName("awg1")).port == FREE_PORT
    assert _core(host, "iface", "addrs", IfName("awg1")) == ("10.8.2.1/24",)


async def _progress(w) -> tuple[int, int, int, int, int, int, bool]:
    got = await w.wire(w.admin, migration_api.Api, "migration", "progress")
    return (got.profiles_done, got.profiles_total, got.devices_done, got.devices_total, got.gateways_done,
            got.gateways_total, got.complete)


async def test_the_move_counts_a_twin_as_moved_only_after_the_poll_saw_its_handshake(tmp_path, monkeypatch, sockdir):
    """Переезд на втором интерфейсе, поднятом подготовкой: состав — устройства с рукопожатием за срок живости
    (телефон Ксюши, iPhone администратора и устройство шлюза, чей аплинк рукопожался при подключении); переехал
    телефон Ксюши. Шлюз — своим счётом, не устройством администратора. Рукопожатие двойника iPhone в модели хоста
    счёт не меняет, пока его не увидел опрос трафика; переехавший iPhone — и профиль администратора переехал, а
    готовность ждёт шлюз."""
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await A.carried(p)
            await A.migration(w)
            state = await w.wire(w.admin, migration_api.Api, "migration", "state")
            adm = await w.wire(w.admin, migration_api.Api, "migration", "progress", A.ADM)
            moved = await _progress(w)
            twin = (await A.own(w, A.ADM))["iPhone"]
            w.agent.model.peer_of(twin.address).handshake = int(w.clock.now().timestamp())
            unseen = await _progress(w)
            P.poll(w)
            seen = await _progress(w)
    assert (state.stage, state.window and state.window.interface) == ("running", "awg1")
    assert (adm.devices_done, adm.devices_total, adm.gateways_total) == (0, 1, 1), "устройство шлюза — в строке профиля"
    assert moved == unseen == (1, 2, 1, 2, 0, 1, False)
    assert seen == (2, 2, 2, 2, 0, 1, False)


async def test_the_card_counts_recently_active_devices_and_shows_the_twins(tmp_path, monkeypatch, sockdir):
    """Профиль Ксюши в переезде: оба её устройства недавно активны (ноутбук — сутки назад, не на связи), переехал
    телефон; видимые записи профиля — двойники, рождённые всем устройствам по порядку номеров."""
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await WPF.carried_late(p)
            await A.migration(w, live=("Ноутбук",))
            got = await w.wire(w.admin, migration_api.Api, "migration", "progress", A.KS)
            shown = await A.own(w, A.KS)
    assert (got.devices_done, got.devices_total, got.gateways_total) == (1, 2, 0)
    assert {name: (int(d.id), int(d.twin_of or 0)) for name, d in shown.items()} == {"Телефон": (10, 3),
                                                                                   "Ноутбук": (11, 4)}
