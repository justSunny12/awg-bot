"""Обзоры администратора — эталоны на стенде над собранной ролью сервера: «🟢» списка профилей и шлюз на связи в нём,
«Трафик» (и трафик через шлюзы вне профилей) и трафик профиля, «Переезд» и переезд профиля — кнопкой главной, ссылкой
без живого меню и при живой главной, ссылкой на профиль, которого нет; что меняет переезд (порт, подсеть, поколение
AWG) и порядок отстающих; длинные обзор переезда и переезд профиля — страницами; счёт обзора переезда против строки
переезда главной.

Цена ошибки: администратор видит на связи не тех, трафик месяца без РФ-строки или с чужими профилями, обзор
переезда «все переехали», когда ждут его собственные устройства, а главная говорит обратное; не узнаёт, что переезд
меняет порт или ядро; листание длинного переезда рисует другой экран; ссылка на пропавший профиль роняет экран вместо
главной.
"""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.migration import api as migration_api
from awgbot.bot import paging
from awgbot.bot.callbacks import ClientCB, Menu, PageCB
from awgbot.bot.keyboards.overview import migration as kb_mig
from awgbot.bot.keyboards.overview import migration_of as kb_mig_of
from awgbot.core.host.model import AwgGen
from awgbot.render.overview import migration as words
from awgbot.render.panel import admin as panel_admin
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WPair
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, run, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_pair_admin import Main, _world
from tests5.bot.screens.test_settings import host

MAIN = (start(""),)


def _shot(sid: str, steps: tuple, world: WorldFn | None = None, ready: tuple = MAIN, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


def people(*, online: bool = True) -> WorldFn:
    """Типичная установка без шлюзов (4.2.0: `_people`); администратор писал боту — ссылка приходит без меню."""
    async def build(w: World) -> None:
        await A.people(w, online=online)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


async def quiet(w: World) -> None:
    """Только администратор: трафика нет, переезда нет."""
    await A.base(w)
    await A.finish(w)


def many(n: int, *, one: bool = False, traffic: bool = True) -> WorldFn:
    """Длинный список (4.2.0: `_paged`): `n` владельцев «Профиль NN» по телефону «Тел NN» — или, с `one`, у Ксюши
    `n` телефонов (не на связи); владельцы — на связи; `traffic` — у `i`-го за месяц ↑(i+1)·0,1 ГБ ↓0,01 ГБ (трафик
    растёт к концу списка), без него трафика за месяц нет, как в мире «Онлайн» 4.2.0."""
    async def build(w: World) -> None:
        await A.base(w)
        devs = []
        if one:
            ks = await P.owner(w, "Ксюша", 2001, limit=n)
            devs = [await P.device(w, 2001, ks, f"Тел {i:02}") for i in range(n)]
        else:
            for i in range(n):
                prof = await P.owner(w, f"Профиль {i:02}", 3000 + i)
                devs.append(await P.device(w, 3000 + i, prof, f"Тел {i:02}"))
        P.poll(w)
        model = w.agent.model
        for i, dev in enumerate(devs):
            peer = model.peer_of(dev.address)
            if traffic:
                peer.rx, peer.tx = peer.rx + (i + 1) * P.G // 10, peer.tx + P.G // 100
            if not one:
                peer.handshake = int(P.NOW.timestamp())
        W.at(w, P.NOW)
        P.poll(w)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


async def _twin_seen(w: World, profile: int, name: str) -> None:
    """Устройство `name` профиля подключилось к своему двойнику: в видимых записях идущего переезда — он сам."""
    twin = (await A.own(w, profile))[name]
    assert twin.twin_of is not None, "в видимых записях — не двойник"
    w.agent.model.peer_of(twin.address).handshake = int(P.NOW.timestamp())


async def moving_far(w: World) -> None:
    """Переезд меняет порт, подсеть и поколение AWG (4.2.0: «порт и ядро меняются»): порт основного интерфейса
    известен (`test_settings.host`), второй поднят на свободном, файл поколения хоста несёт цель выше нынешнего.
    Состав: у администратора ждут оба устройства, у Ксюши переехал телефон и ждёт ноутбук, у Бори переехал
    планшет — остаток 2, 1 и 0."""
    host(w)
    await A.people(w)
    for profile, name in ((A.ADM, "MacBook"), (A.KS, "Ноутбук"), (WP.BR, "Планшет")):
        w.agent.model.peer_of((await A.own(w, profile))[name].address).handshake = int(P.NOW.timestamp()) - 86400
    P.poll(w)
    await A.migration(w)
    await _twin_seen(w, WP.BR, "Планшет")
    P.poll(w)
    # модель хоста отвечает «файла поколения нет»: исход теста — вместо её ответа, а не в очередь за ним
    w.agent.host.reset("host.awg_gen").answer_with("host.awg_gen", lambda: AwgGen(applied=1, target=2, module_built=""))
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


def moving_many(n: int, *, one: bool = False, moved: bool = False) -> WorldFn:
    """Переезд длинного списка: `n` владельцев «Профиль NN» по телефону «Тел NN» — или, с `one`, у Ксюши `n`
    телефонов; все подключались час назад — в составе, никто ещё не переехал. `moved` — каждый телефон подключился
    к своему двойнику, и администратор переезд отменил: двойники пережили отмену."""
    async def build(w: World) -> None:
        host(w)
        await A.base(w)
        devs = []
        owners = []
        if one:
            ks = await P.owner(w, "Ксюша", 2001, limit=n)
            owners.append(ks)
            devs = [await P.device(w, 2001, ks, f"Тел {i:02}") for i in range(n)]
        else:
            for i in range(n):
                prof = await P.owner(w, f"Профиль {i:02}", 3000 + i)
                owners.append(prof)
                devs.append(await P.device(w, 3000 + i, prof, f"Тел {i:02}"))
        P.poll(w)
        W.at(w, P.NOW)
        for dev in devs:
            w.agent.model.peer_of(dev.address).handshake = int(P.NOW.timestamp()) - 3600
        P.poll(w)
        await w.wire(w.admin, migration_api.Api, "migration", "prepare", None, None)
        await w.wire(w.admin, migration_api.Api, "migration", "start")
        if moved:
            for prof in owners:
                for name in [f"Тел {i:02}" for i in range(n)] if one else [d.name for d in devs if d.profile == prof]:
                    await _twin_seen(w, prof, name)
            P.poll(w)
            await w.wire(w.admin, migration_api.Api, "migration", "cancel")
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def _mig_page(page: int) -> tuple[str, str]:
    return press(PageCB(screen=kb_mig.SCREEN, ref=0, page=page, back=Menu(action=kb_mig.SCREEN).pack()).pack())


def _mig_of_page(page: int) -> tuple[str, str]:
    back = ClientCB(action=kb_mig_of.ACTION, client_id=A.KS).pack()
    return press(PageCB(screen=kb_mig_of.SCREEN, ref=A.KS, page=page, back=back).pack())


ONLINE, TRAFFIC, MIGRATION = press("m:online"), press("m:traffic"), press("m:migration")
KS_MIGRATION = start(f"migration-{A.KS}")
KS_TRAFFIC = start(f"traffic-{A.KS}")
PAGED = (
    _shot("adm.paged.online.1", (ONLINE,), many(1, traffic=False)),
    _shot("adm.paged.online.25", (ONLINE,), many(25, traffic=False)),
    _shot("adm.paged.online.61", (ONLINE,), many(61, traffic=False)),
    _shot("adm.paged.online.61.p2", (ONLINE, press("pg|online|0|1|m:online")), many(61, traffic=False)),
    _shot("adm.paged.online.61.p3", (press("pg|online|0|2|m:online"),), many(61, traffic=False), ready=MAIN + (ONLINE,)),
    _shot("adm.paged.online.61.again", (start("online"),), many(61, traffic=False),
          ready=MAIN + (ONLINE, press("pg|online|0|1|m:online"))),
    _shot("adm.paged.online.61.menu", (press("m:main"),), many(61, traffic=False),
          ready=MAIN + (ONLINE, press("pg|online|0|1|m:online"))),
    _shot("adm.paged.traffic.1", (TRAFFIC,), many(1)),
    _shot("adm.paged.traffic.25", (TRAFFIC,), many(25)),
    _shot("adm.paged.traffic.61", (TRAFFIC,), many(61)),
    _shot("adm.paged.traffic.61.p3", (press("pg|traffic|0|2|m:traffic"),), many(61), ready=MAIN + (TRAFFIC,)),
    _shot("adm.paged.traffic.61.again", (start("traffic"),), many(61),
          ready=MAIN + (TRAFFIC, press("pg|traffic|0|1|m:traffic"))),
    _shot("adm.paged.trdev.1", (KS_TRAFFIC,), many(1, one=True), ready=()),
    _shot("adm.paged.trdev.25", (KS_TRAFFIC,), many(25, one=True), ready=()),
    _shot("adm.paged.trdev.61", (start(""), KS_TRAFFIC), many(61, one=True), ready=()),
    _shot("adm.paged.trdev.61.p2", (KS_TRAFFIC, press(f"pg|traffic_dev|{A.KS}|1|c:traffic:{A.KS}")),
          many(61, one=True), ready=()),
    _shot("adm.paged.trdev.61.back", (KS_TRAFFIC, TRAFFIC), many(61, one=True), ready=()),
    _shot("adm.paged.migration.61", (MIGRATION,), moving_many(61), title="обзор переезда, 61 профиль — стр. 1 из 7"),
    _shot("adm.paged.migration.61.p3", (_mig_page(6),), moving_many(61), ready=MAIN + (MIGRATION,),
          title="последняя страница обзора — стр. 7 из 7"),
    _shot("adm.paged.migcl.61", (KS_MIGRATION,), moving_many(61, one=True),
          title="переезд профиля, 61 устройство — стр. 1 из 7"),
    _shot("adm.paged.migcl.61.p2", (_mig_of_page(1),), moving_many(61, one=True), ready=MAIN + (KS_MIGRATION,),
          title="листание вперёд — стр. 2 из 7, счёт профиля в шапке"),
)
ALONE = PAGED + (
    _shot("adm.online", (press("m:online"),), people()),
    _shot("adm.online.empty", (press("m:online"),), people(online=False)),
    _shot("adm.link.online", (start("online"),), people(), ready=()),
    _shot("adm.traffic.empty", (press("m:traffic"),), quiet),
    _shot("adm.migration.empty", (press("m:migration"),), quiet),
    _shot("adm.migration.params", (MIGRATION,), moving_far,
          title="обзор переезда: меняются порт, подсеть и поколение AWG, отстающие по убыванию остатка"),
    _shot("adm.link.migration_cl.spread", (start(f"migration-{A.ADM}"),), moving_far, ready=(),
          title="переезд профиля: ждут оба устройства, у каждого — последнее подключение"),
)
# мир со шлюзом, несущим трафик (`world_admin.carried`): РФ-строки трафика и переезд профилей — как на главной 4.2.0
CARRIED, MOVING = Main(), Main(moving=True)


async def _gateway_up(p: Pair) -> None:
    """Тот же мир, и линк шлюза отвечает: аплинк рукопожался на такте живости (один — люди остаются на связи)."""
    await _world(p, CARRIED, Releases())
    await WPair.alive(p, 1, uplink=True)
    P.poll(p.server.world)


PAIRED: tuple[tuple[Shot, Main | Callable[[Pair], Awaitable[None]]], ...] = (
    (_shot("adm.traffic", (press("m:traffic"),)), CARRIED),
    (_shot("adm.traffic.old_back", (press("m:traffic_local"),)), CARRIED),
    (_shot("adm.link.traffic", (start("traffic"),), ready=()), CARRIED),
    (_shot("adm.link.traffic_local", (start("traffic_local"),), ready=()), CARRIED),
    (_shot("adm.link.traffic.live", (start(""), start("traffic")), ready=()), CARRIED),
    (_shot("adm.link.traffic_local.live", (start(""), start("traffic_local")), ready=()), CARRIED),
    (_shot("adm.link.traffic_dev", (start(f"traffic-{A.KS}"),), ready=()), CARRIED),
    (_shot("adm.link.traffic_dev.idle", (start(f"traffic-{A.KS}"),), ready=()), CARRIED),
    (_shot("adm.link.traffic.new", (start(""), start(f"traffic-{A.KS}-t-n")), ready=()), CARRIED),
    (_shot("adm.link.traffic_dev.missing", (start("traffic-99"),), ready=()), CARRIED),
    (_shot("adm.link.traffic_dev.gw", (start(f"traffic-{A.ADM}"),), ready=(),
           title="трафик профиля администратора со шлюзом: у шлюза нет РФ-ветки, имя в пути — под остаток"), CARRIED),
    (_shot("adm.migration", (press("m:migration"),)), MOVING),
    (_shot("adm.link.migration", (start("migration"),), ready=()), MOVING),
    (_shot("adm.link.migration_cl", (start(f"migration-{A.KS}"),), ready=()), MOVING),
    (_shot("adm.link.migration_cl.missing", (start("migration-99"),), ready=()), MOVING),
    (_shot("adm.online.gw", (ONLINE,), title="онлайн: шлюз на связи — в блоке устройств, в счёт не входит"),
     _gateway_up),
    (_shot("adm.traffic.outside", (TRAFFIC,), title="трафик: РФ-доступ вне профилей под РФ-итогом"),
     Main(people=False, rf=P.G)),
)
REMOVED = {
    # РФ-строки трафика в 5.0.0 — по РФ-трафику месяца, а не по развёрнутости доступа: без РФ-трафика вид тот же, что
    # у adm.paged.traffic.1 и adm.paged.trdev.1 (профиль без трафика — администратор — там тоже выпал)
    "adm.traffic.no_rf", "adm.traffic.no_feature", "adm.link.traffic_dev.no_feature",
    # РФ-доля у профилей — adm.traffic; выключенный доступ её не прячет, вид тот же (как и на главной — adm.main.rf_kept)
    "adm.traffic.rf_on", "adm.traffic.rf_off",
    # «вне профилей» — одна строка, откуда бы ни пришёл прирост (удалённое устройство — частный случай разницы итога
    # сервера и суммы устройств, её считает агент: test_pair_admin, учёт через шлюзы): вид — adm.traffic.outside;
    # порог 0,01 ГБ — tests5/bot/overview/test_overview.py, порог «вне профилей»
    "adm.traffic.outside.deleted", "adm.traffic.outside.min", "adm.traffic.outside.noise",
    # страница за концом сократившегося списка — последняя: общее листание таблиц, tests5/bot/test_table_pages.py
    "adm.paged.online.clamp",
    # одна строка — без листания: adm.migration, adm.link.migration_cl; 25 строк в 5.0.0 листаются тем же правилом,
    # что и 61 (больше двенадцати — по десять), граница — tests5/bot/test_table_pages.py
    "adm.paged.migration.1", "adm.paged.migration.25", "adm.paged.migcl.1", "adm.paged.migcl.25",
    # «⬅️ Назад» больше нет: шаг пути «Переезд» — adm.migration
    "adm.paged.migcl.61.back",
}
SHOTS = ALONE + tuple(c[0] for c in PAIRED)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_the_overviews_are_what_the_admin_saw_in_the_previous_version(shot, named_host, tmp_path, monkeypatch,
                                                                            sockdir):
    monkeypatch.setattr(paging, "_pages", {})
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_overviews_with_a_gateway_are_what_the_admin_saw(case, named_host, tmp_path, monkeypatch, sockdir):
    monkeypatch.setattr(paging, "_pages", {})
    shot, m = case
    releases = Releases()
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": releases}) as p:
        with p.sessions():
            await (_world(p, m, releases) if isinstance(m, Main) else m(p))
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})


async def _moving_late(p: Pair) -> None:
    """Переезд, где ждут и устройства администратора, и ноутбук Ксюши (рукопожался сутки назад — в составе, но не
    переехал): в обзоре два профиля «⏳», ни одного «🟢»."""
    w = p.server.world
    await A.carried(p)
    await A.migration(w, live=("Ноутбук",))
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


@pytest.mark.parametrize("world", [None, _moving_late], ids=["moving", "moving_late"])
async def test_the_move_overview_adds_up_to_the_move_line_of_the_main(world, named_host, tmp_path, monkeypatch,
                                                                      sockdir):
    """Сколько профилей переехало целиком и из скольких — одно и то же на главной и по записям обзора: профиль
    администратора в обзоре есть, шлюзы — ни там, ни там."""
    monkeypatch.setattr(paging, "_pages", {})
    releases = Releases()
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": releases}) as p:
        with p.sessions():
            if world is None:
                await _world(p, MOVING, releases)
            else:
                await world(p)
            main = await run(Shot("main", "admin", MAIN, me=ADMIN), p.server)
            over = await run(Shot("overview", "admin", (press("m:migration"),), me=ADMIN), p.server)
    shown = [[c.body for c in rec.calls if c.body][-1] for rec in (main, over)]
    rows = []
    for sign, d, t in re.findall(r">(🟢|⏳) [^<]+</tg-button></td><td align=\"right\">📱 (\d+) из (\d+)</td>", shown[1]):
        rows.append((sign, int(d), int(t)))
        assert words.devices(int(d), int(t)) in shown[1]
    assert rows, shown
    done = sum(1 for _, d, t in rows if d == t)
    assert done == sum(1 for sign, _, _ in rows if sign == "🟢")
    # строка главной — словами главной с теми же числами: обзор и главная считают одно и то же
    [(_, said)] = panel_admin.migration_facts((done, len(rows), 0, 0, 0, 0))
    assert shown[0].count(said) == 1, (said, shown[0])
