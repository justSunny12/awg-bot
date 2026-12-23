"""«🇷🇺 РФ-доступ» профиля у трёх ролей — эталоны по целевой карте экранов на стенде двух ролей (сервер и шлюз,
доступ через шлюзы развёрнут и выдан операциями администратора): панель отметок во всех состояниях доступа
(работает, ещё не пропускает, обвязка сломана, закрыт), «✅ Применить», свои сайты, ввод пачкой с отказами и снимком
всех отказов, удаление по метке, очистка из вопроса; свой и чужой профиль у администратора, переданное у гостя.

Цена ошибки: пользователь видит «вкл на всех», когда трафик через шлюз не идёт; узнаёт причину, скрытую
администратором; администратор щёлкает устройство, которым управляет держатель; удаление сносит соседний адрес
после сдвига списка; итог ввода теряет отказы без следа.
"""
from __future__ import annotations

import itertools
import sqlite3
from typing import Any, Awaitable, Callable, Sequence

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import UP_STREAK, DeviceSwitch
from awgbot.bot.callbacks import CancelCB, FriendCB, Menu, RoutingCB
from awgbot.bot.handlers.rfaccess import common
from awgbot.bot.keyboards.common import entry_tag
from awgbot.bot.store import snaps
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WF
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Step, press, start, take, text
from tests5.bot.screens.kit.world import ADMIN, PERSON, World
from tests5.bot.screens.kit.world_updates import Releases

OWNER = 1000                                    # «Вася», передавший устройства гостю (`CLIENT_TG` 4.2.0)
PairWorld = Callable[[Pair], Awaitable[None]]
After = Callable[[World], Awaitable[None]]
IDS: dict[str, int] = {}                        # номера мира снимка (профили, устройства) — для данных кнопок
BAD = " ".join(f"bad{i:02d}..ru" for i in range(40))
THREE = ("gosuslugi.ru", "sber.ru", "ya.ru")
KS_THREE = ("gosuslugi.ru", "kinopoisk.ru", "ozon.ru")


def rt(action: str, ref: str = "me", *, idx: int = -1, tag: str = "", entry: str = "") -> Step:
    """Нажатие кнопки раздела; номер — из мира снимка (`IDS`), метка адреса — по самому адресу."""
    def data() -> str:
        return RoutingCB(action=action, ref=IDS[ref], idx=idx, tag=entry_tag(entry) if entry else tag).pack()
    return ("press", data)


MAIN = start("")
PANEL, SITES, ADD, ADD_S = rt("panel"), rt("sites"), rt("add", tag="panel"), rt("add")
SNAP = start(lambda: "list-snap-snapkey001")


async def _gateway(p: Pair, resolver: bool) -> World:
    """Шлюз подключён к серверу с развёрнутым доступом; `resolver` — резолвер обвязки на хосте (нет — самопроверка
    не проходит). Часы — за `LEAD` до `NOW`."""
    w = p.server.world
    w.agent.model.dnsmasq = resolver
    W.at(w, P.NOW - P.LEAD)
    await W.admin(w)
    await A.routing(w)
    await WP.join(p)
    return w


async def _live(p: Pair, ticks: int) -> None:
    """`ticks` тактов живости над шлюзом, часы на `NOW`, живость AWG замерена."""
    await WP.alive(p, ticks)
    W.at(p.server.world, P.NOW)
    await P.alive(p.server.world)


async def _switch_off(w: World, uid: int, profile: int, names: Sequence[str]) -> None:
    if names:
        await w.wire(uid, routing_api.Api, "routing", "subject_put", profile,
                     [DeviceSwitch(IDS[n], False) for n in names])


async def _domains(w: World, uid: int, profile: int, domains: Sequence[str]) -> None:
    if domains:
        await w.wire(uid, routing_api.Api, "routing", "domains_add", profile, list(domains))


async def _owner_allowed(w: World) -> None:
    """«Пете», чьё устройство держит «Вася», доступ тоже выдан."""
    held = await w.wire(PERSON, devices_api.Api, "devices", "held", (await w.wire(PERSON, access_api.Api, "access",
                                                                                   "whoami")).holder)
    await P.rf(w, P.OTHER, int(held[0].owner.profile))


def vasya(devices: Sequence[str] = ("Телефон", "Ноутбук"), *, rf: bool = True, off: Sequence[str] = (),
          lend: Sequence[str] = (), holds: bool = False, domains: Sequence[str] = (), ticks: int = UP_STREAK,
          resolver: bool = True, after: After | None = None) -> PairWorld:
    """Владелец «Вася» (чат `PERSON`): устройства по порядку; `lend` — переданы держателю «Артём»; `holds` — держит
    «Телефон Пети»; `rf` — доступ выдан (включён на всех, кроме `off`); свои сайты `domains` — от него."""
    async def build(p: Pair) -> None:
        w = await _gateway(p, resolver)
        cid = IDS["me"] = await P.owner(w, "Вася", PERSON)
        for name in devices:
            IDS[name] = int((dev := await P.device(w, PERSON, cid, name)).id)
            if name in lend:
                await P.lend(w, PERSON, dev, P.GUEST, label="Артём")
        if holds:
            await P.hold(w, PERSON)
        if rf:
            await P.rf(w, PERSON, cid)
            await _switch_off(w, PERSON, cid, off)
            await _domains(w, PERSON, cid, domains)
        await _live(p, ticks)
        if after is not None:
            await after(w)
    return build


def artem(devices: Sequence[str] = ("Телефон Артёма", "Ноутбук Артёма"), *, rf: bool = True,
          domains: Sequence[str] = (), after: After | None = None) -> PairWorld:
    """Гость «Артём» (чат `P.GUEST`) держит устройства «Васи» (`OWNER`); доступ выдан профилю «Васи»; свои сайты
    `domains` — гостя, на его профиле держателя."""
    async def build(p: Pair) -> None:
        w = await _gateway(p, True)
        cid = IDS["owner"] = await P.owner(w, "Вася", OWNER)
        for name in devices:
            dev = await P.device(w, OWNER, cid, name)
            IDS[name] = int(dev.id)
            await P.lend(w, OWNER, dev, P.GUEST, label="Артём")
        if rf:
            await P.rf(w, OWNER, cid)
        who = await w.wire(P.GUEST, access_api.Api, "access", "whoami")
        IDS["me"] = int(who.holder)
        await _domains(w, P.GUEST, IDS["me"], domains)
        await _live(p, UP_STREAK)
        if after is not None:
            await after(w)
    return build


def ksyusha(*, off: Sequence[str] = (), domains: Sequence[str] = (), revoke: bool = False) -> PairWorld:
    """Типичная установка со шлюзом (`world_profiles.carried_late`): администратор смотрит «Ксюшу» (доступ выдан),
    «Борю» (не выдан) и себя; `off` — устройства «Ксюши», выключенные администратором; `domains` — её сайты от
    администратора; `revoke` — разрешение затем отозвано."""
    async def build(p: Pair) -> None:
        await WF.carried_late(p)
        w = p.server.world
        IDS.update(me=WF.KS, borya=WF.BR, own=A.ADM)
        IDS.update({name: int(d.id) for name, d in (await A.own(w, WF.KS)).items()})
        await _switch_off(w, w.admin, WF.KS, off)
        await _domains(w, w.admin, WF.KS, domains)
        if revoke:
            await w.wire(w.admin, routing_api.Api, "routing", "grants_put", [WF.KS], False)
    return build


async def admin_alone(p: Pair) -> None:
    """Единственное устройство администратора — шлюз «NASPi» в слоте."""
    await A.carried(p, people=False)
    await W.seen(p.server.world, p.server.world.admin, "Admin")
    IDS["own"] = A.ADM


def _c(sid: str, steps: tuple[Step, ...], world: PairWorld, title: str, *ready: Step) -> tuple[Shot, PairWorld]:
    return Shot(sid, "client", steps, None, title, ready=ready), world


def _g(sid: str, steps: tuple[Step, ...], world: PairWorld, title: str, *ready: Step) -> tuple[Shot, PairWorld]:
    return Shot(sid, "guest", steps, None, title, me=P.GUEST, ready=ready), world


def _a(sid: str, steps: tuple[Step, ...], world: PairWorld, title: str, *ready: Step) -> tuple[Shot, PairWorld]:
    return Shot(sid, "admin", steps, None, title, me=ADMIN, ready=ready), world


TWO, ONE = vasya(), vasya(("Телефон",))
SITES3 = vasya(domains=THREE)
KS, KS3 = ksyusha(), ksyusha(domains=KS_THREE)
TO_SNAP = (MAIN, PANEL, SITES, ADD_S, text(BAD))

CLIENT = (
    _c("cl.link.rf", (start("rf"),), TWO, "ссылка на РФ-доступ"),
    _c("cl.link.rf_hidden", (start("rf"),), vasya(("Телефон",), rf=False), "ссылка на РФ-доступ без разрешения"),
    _c("cl.rf.panel", (PANEL,), TWO, "🇷🇺 РФ-доступ: включён", MAIN),
    _c("cl.rf.panel.off", (PANEL,), vasya(("Телефон",), off=("Телефон",)), "🇷🇺 РФ-доступ: выключен", MAIN),
    _c("cl.rf.panel.down", (PANEL,), vasya(("Телефон",), ticks=UP_STREAK - 1),
       "🇷🇺 РФ-доступ: шлюз не пропускает", MAIN),
    _c("cl.rf.panel.broken", (PANEL,), vasya(("Телефон",), resolver=False),
       "🇷🇺 РФ-доступ: самопроверка доступа не прошла", MAIN),
    _c("cl.rf.panel.mixed", (PANEL,), vasya(("Телефон", "Ноутбук", "Планшет"), lend=("Планшет",), holds=True,
                                            domains=("sber.ru",)),
       "🇷🇺 РФ-доступ: переданное и чужое, свой адрес", MAIN),
    _c("cl.rf.panel.empty", (PANEL,), vasya(()), "🇷🇺 РФ-доступ: устройств нет", MAIN),
    _c("cl.rf.panel.hidden", (PANEL,), vasya(rf=False), "РФ-доступ не выдан — отказ", MAIN),
    _c("cl.rf.dev", (rt("dev", "Ноутбук"),), TWO, "отметить устройство — ряд «✅ Применить»", MAIN, PANEL),
    _c("cl.rf.dev.apply", (rt("apply"),), TWO, "отметка применена — всплывашка по имени, ряд снова «⬅️ Назад»",
       MAIN, PANEL, rt("dev", "Ноутбук")),
    _c("cl.rf.all.apply", (rt("apply"),), TWO, "«✅ Все устройства» снято и применено", MAIN, PANEL, rt("all")),
    _c("cl.rf.all.off", (rt("all"),), TWO, "выключить все", MAIN, PANEL),
    _c("cl.rf.all.on", (rt("all"),), vasya(("Телефон",), off=("Телефон",)), "включить все", MAIN, PANEL),
    _c("cl.rf.all.none", (rt("all"),), vasya(()), "включить все без устройств", MAIN, PANEL),
    _c("cl.rf.lent", (rt("lent", "Планшет"),), vasya(("Телефон", "Планшет"), lend=("Планшет",)),
       "переданное в разделе — всплывашка", MAIN, PANEL),
    _c("cl.rf.dev.lent", (rt("dev", "Планшет"),), vasya(("Телефон", "Планшет"), lend=("Планшет",)),
       "переключить переданное старой кнопкой — отказ", MAIN, PANEL),
    _c("cl.rf.panel.held", (PANEL,), vasya(holds=True, after=_owner_allowed),
       "панель: и своё, и переданное другом с разрешённым доступом", MAIN),
    _c("cl.rf.panel.sites", (PANEL,), vasya(domains=THREE), "панель: своих сайтов больше двух — хвост счётом", MAIN),
    _c("cl.rf.sites.empty", (SITES,), TWO, "📋 Сайты: пусто", MAIN, PANEL),
    _c("cl.rf.sites", (SITES,), SITES3, "📋 Сайты: список", MAIN, PANEL),
    _c("cl.rf.sites.many", (SITES,), vasya(domains=tuple(f"site{i:02d}.ru" for i in range(1, 15))),
       "📋 Сайты: первая страница", MAIN, PANEL),
    _c("cl.rf.add", (ADD,), TWO, "➕ Сайт из раздела — приглашение", MAIN, PANEL),
    _c("cl.rf.add.done", (text("sber.ru https://www.ya.ru/path не домен"),), TWO, "➕ Сайт — итог на разделе",
       MAIN, PANEL, ADD),
    _c("cl.rf.add.sites", (text("vk.com"),), SITES3, "➕ Сайт из «Сайтов» — итог на «Сайтах»", MAIN, PANEL, SITES,
       ADD_S),
    _c("cl.rf.add.cancel", (("press", lambda: CancelCB(kind=common.SITES, ref=IDS["me"]).pack()),), SITES3,
       "➕ Сайт — «✖️ Отмена»", MAIN, PANEL, SITES, ADD_S),
    _c("cl.rf.add.start", (MAIN,), ONE, "/start во время ввода сайтов — главная, не адрес", MAIN, PANEL, ADD),
    _c("cl.rf.add.start_sub", (start("sub"),), ONE, "/start sub во время ввода сайтов — подписка на месте приглашения",
       MAIN, PANEL, ADD),
    _c("cl.rf.add.start_sub.back", (press(Menu(action="main").pack()),), ONE,
       "«В меню» с подписки, открытой ссылкой во время ввода", MAIN, PANEL, ADD, start("sub")),
    _c("cl.rf.del", (rt("del", idx=0, entry="gosuslugi.ru"),), SITES3, "удалить адрес", MAIN, PANEL, SITES),
    _c("cl.rf.del.stale", (rt("del", idx=0, tag="zz"),), SITES3, "удалить адрес из изменившегося списка — отказ",
       MAIN, PANEL, SITES),
    _c("cl.rf.clear", (rt("clear"),), SITES3, "🗑 Очистить — подтверждение", MAIN, PANEL, SITES),
    _c("cl.rf.clear.yes", (rt("clear_yes"),), SITES3, "🗑 Очистить — итог", MAIN, PANEL, SITES, rt("clear")),
    _c("cl.snap.sites.report", (text(BAD),), SITES3, "40 неадресов — «и ещё 35» ссылкой", *TO_SNAP[:-1]),
    _c("cl.snap.sites.open", (SNAP,), SITES3, "снимок отказов у пользователя", *TO_SNAP),
    _c("cl.snap.trace.sites", (start("list-snap-snapkey001-n"),), SITES3,
       "итог «➕ Сайт» — по ссылке «-n» следом из итога и «Скрыть»", *TO_SNAP),
    _c("cl.snap.sites.back", (SITES,), SITES3, "«⬅️ Назад» — «📋 Свои сайты»", *TO_SNAP, SNAP),
)

GUEST = (
    _g("gst.link.rf", (start("rf"),), artem(("Телефон Артёма",)), "ссылка на РФ-доступ"),
    _g("gst.rf.panel", (PANEL,), artem(), "🇷🇺 РФ-доступ гостя", MAIN),
    _g("gst.rf.hidden", (PANEL,), artem(rf=False), "РФ-доступ не выдан — отказ", MAIN),
    _g("gst.rf.dev", (rt("dev", "Телефон Артёма"),), artem(), "переключить устройство", MAIN, PANEL),
    _g("gst.rf.sites", (SITES,), artem(), "📋 Сайты гостя", MAIN, PANEL),
    _g("gst.rf.add.done", (text("sber.ru"),), artem(), "➕ Сайт гостя — итог", MAIN, PANEL, SITES, ADD_S),
    _g("gst.rf.back", (press(FriendCB(action="refresh").pack()),), artem(), "«Назад» из раздела — главная гостя",
       MAIN, PANEL),
    _g("gst.snap.sites.report", (text(BAD),), artem(), "гость: 40 неадресов — «и ещё 35» ссылкой", *TO_SNAP[:-1]),
    _g("gst.snap.trace.sites", (start("list-snap-snapkey001-n"),), artem(),
       "гость: итог «➕ Сайт» — по ссылке «-n» следом из итога и «Скрыть»", *TO_SNAP),
    _g("gst.snap.sites.open", (SNAP,), artem(), "гость: снимок отказов", *TO_SNAP),
)

KS_PANEL = (MAIN, PANEL)
KS_SNAP = (MAIN, PANEL, SITES, ADD_S, text(BAD))
ADMINS = (
    _a("adm.rf.own", (rt("panel", "own"),), KS, "свой РФ-доступ", MAIN),
    _a("adm.rf.own.empty", (rt("panel", "own"),), admin_alone, "свой РФ-доступ без устройств", MAIN),
    _a("adm.rf.client", (PANEL,), KS, "РФ-доступ профиля из карточки", MAIN),
    _a("adm.rf.denied", (rt("panel", "borya"),), KS, "профилю РФ-доступ не выдан", MAIN),
    _a("adm.rf.dev", (rt("dev", "Телефон"),), KS, "отметить устройство — ряд «✅ Применить»", *KS_PANEL),
    _a("adm.rf.dev.apply", (rt("apply"),), KS, "отметка применена — всплывашка по имени, ряд снова «⬅️ Назад»",
       *KS_PANEL, rt("dev", "Телефон")),
    _a("adm.rf.dev.revert", (rt("dev", "Телефон"),), KS, "отметку вернули — «✅ Применить» ушла", *KS_PANEL,
       rt("dev", "Телефон")),
    _a("adm.rf.all", (rt("all"),), KS, "«✅ Все устройства» при всех включённых — снимает отметки, не применяет",
       *KS_PANEL),
    _a("adm.rf.all.apply", (rt("apply"),), KS, "снятые отметки применены — «РФ-доступ: выключен N»", *KS_PANEL,
       rt("all")),
    _a("adm.rf.apply.stale", (rt("apply"),), KS, "«✅ Применить» без отметок (кнопка из старого сообщения) — отказ",
       MAIN),
    _a("adm.rf.sites.empty", (SITES,), KS, "сайты, пусто", *KS_PANEL),
    _a("adm.rf.add", (ADD,), KS, "добавить сайты: приглашение", *KS_PANEL),
    _a("adm.rf.add.done", (text("kinopoisk.ru https://www.ozon.ru/catalog не домен"),), KS,
       "добавить сайты: отчёт и раздел", *KS_PANEL, ADD),
    _a("adm.rf.sites", (SITES,), KS3, "сайты списком", *KS_PANEL),
    _a("adm.rf.del", (rt("del", idx=1, entry="kinopoisk.ru"),), KS3, "убрать сайт", *KS_PANEL, SITES),
    _a("adm.rf.clear", (rt("clear"),), KS3, "очистить список?", *KS_PANEL, SITES),
    _a("adm.rf.clear.yes", (rt("clear_yes"),), KS3, "список очищен", *KS_PANEL, SITES, rt("clear")),
    _a("adm.rf.all.denied", (rt("all", "borya"),), KS, "«все» у профиля без разрешения — отказ", MAIN),
    _a("adm.rf.del.stale_idx", (rt("del", idx=9, entry="kinopoisk.ru"),), KS3,
       "убрать сайт: номер за концом списка — отказ", *KS_PANEL, SITES),
    _a("adm.rf.del.stale_tag", (rt("del", idx=1, tag="deadbeef"),), KS3, "убрать сайт: метка не та — отказ, сосед цел",
       *KS_PANEL, SITES),
    _a("adm.rf.del.revoked", (rt("del", idx=1, entry="kinopoisk.ru"),), ksyusha(domains=KS_THREE, revoke=True),
       "убрать сайт после отзыва разрешения — отказ", MAIN),
    _a("adm.rf.sites.add.done", (text("z.ru"),), KS3,
       "добавить сайт из «Сайтов» профиля — снова «Сайты», «Назад» в его раздел", *KS_PANEL, SITES, ADD_S),
    _a("adm.rf.devs", (rt("devs"),), ksyusha(off=("Ноутбук",)),
       "старое действие «устройства» — раздел профиля, одно устройство выключено", MAIN),
    _a("adm.rf.dev.last", (rt("dev", "Ноутбук"),), ksyusha(off=("Ноутбук",)),
       "включили вручную последнее — «✅ Выбрать все»", *KS_PANEL),
    _a("adm.snap.sites.report", (text(BAD),), KS3, "40 неадресов — «и ещё 35» ссылкой на снимок всех отказов",
       *KS_SNAP[:-1]),
    _a("adm.snap.sites.open", (SNAP,), KS3, "снимок отказов: на месте живого меню, стр. 1 из 2", *KS_SNAP),
    _a("adm.snap.sites.p2", (press("pg|ls_snap|0|1|ls:snap:0:snapkey001:0"),), KS3, "снимок отказов, стр. 2",
       *KS_SNAP, SNAP),
    _a("adm.snap.trace.sites", (start(lambda: f"cl-{IDS['me']}-n"),), KS3,
       "итог «➕ Сайт» над «📋 Свои сайты» — при новом меню ниже следом из итога и «Скрыть»", *KS_SNAP),
    _a("adm.snap.sites.back", (SITES,), KS3, "«⬅️ Назад» — «📋 Свои сайты» профиля", *KS_SNAP, SNAP),
    _a("adm.snap.sites.failed", (text(BAD),), KS3, "снимок не записан — итог тот же, «и ещё 35» текстом",
       *KS_SNAP[:-1]),
)

CASES = CLIENT + GUEST + ADMINS
BY_ID = {c[0].id: c for c in CASES}
SHOTS = tuple(c[0] for c in CASES)
# экраны, которых в 4.2.0 не было: обвязка доступа сломана (самопроверка не прошла) — то же «временно недоступен»
ADDED = {"cl.rf.panel.broken", "cl.rf.panel.held", "cl.rf.panel.sites"}
REMOVED: set[str] = set()
NO_SNAP = {"adm.snap.sites.failed"}           # снимок отказов не записался — хвост текстом


def _keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ключи снимков по порядку, как у эталонов: случайный ключ эталон не зафиксировал бы."""
    n = itertools.count(1)
    monkeypatch.setattr(snaps, "new_key", lambda: f"snapkey{next(n):03d}")


def _no_room(*_: Any) -> str:
    raise sqlite3.OperationalError("database or disk is full")


async def _take(shot: Shot, world: PairWorld, tmp_path, monkeypatch, sockdir) -> str:
    IDS.clear()
    _keys(monkeypatch)
    if shot.id in NO_SNAP:
        monkeypatch.setattr(snaps, "_keep", _no_room)
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            return await take(shot, p.server)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_rf_access_section_is_the_one_of_the_target_map(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    block = await _take(shot, world, tmp_path, monkeypatch, sockdir)
    catalog.check(shot.role, {shot.id: block})


async def _silent_pause(w: World) -> None:
    await P.block(w, IDS["me"], "admin_silent", 0)


async def _silent_block(w: World) -> None:
    await P.block(w, IDS["me"], "admin_silent", None)


async def _silent_pause_of_the_owner(w: World) -> None:
    await P.block(w, IDS["owner"], "admin_silent", 0)


async def _silent_block_of_the_owner(w: World) -> None:
    await P.block(w, IDS["owner"], "admin_silent", None)


HIDDEN = {
    "cl.rf.panel": lambda after: vasya(after=after),
    "cl.rf.dev.apply": lambda after: vasya(after=after),
    "cl.rf.add.done": lambda after: vasya(after=after),
    "cl.rf.panel.hidden": lambda after: vasya(rf=False, after=after),
}


GUESTS = {"gst.rf.panel": lambda after: artem(after=after), "gst.rf.add.done": lambda after: artem(after=after)}


@pytest.mark.skipif(catalog.updating(), reason="сверка с уже записанным эталоном")
@pytest.mark.parametrize("after", [_silent_pause_of_the_owner, _silent_block_of_the_owner], ids=["silent-pause", "silent-block"])
@pytest.mark.parametrize("sid", sorted(GUESTS))
async def test_what_is_hidden_from_the_guest_leaves_his_section_the_same(sid, after, tmp_path, monkeypatch, sockdir):
    shot = BY_ID[sid][0]
    block = await _take(shot, GUESTS[sid](after), tmp_path, monkeypatch, sockdir)
    catalog.check(shot.role, {sid: block})


@pytest.mark.skipif(catalog.updating(), reason="сверка с уже записанным эталоном")
@pytest.mark.parametrize("after", [_silent_pause, _silent_block], ids=["silent-pause", "silent-block"])
@pytest.mark.parametrize("sid", sorted(HIDDEN))
async def test_a_hidden_pause_or_a_silent_block_shows_the_same_section(sid, after, tmp_path, monkeypatch, sockdir):
    """Причина, скрытая администратором, не видна ни в панели, ни в итоге, ни в отказе: тот же эталон."""
    shot = BY_ID[sid][0]
    block = await _take(shot, HIDDEN[sid](after), tmp_path, monkeypatch, sockdir)
    catalog.check(shot.role, {sid: block})
