"""Обзорные экраны администратора над подставным агентом: «Трафик» и трафик профиля, «Переезд» и переезд профиля,
кнопка уведомления «📦 Без владельца».

Цена ошибки: страницы теряют или повторяют записи; профиль без трафика или удалённый профиль попадают в
список; профиль администратора выпадает из переезда, и обзор расходится со счётом главной; отказ агента показан
экраном с нулями («никого нет»); пропавший профиль роняет экран вместо всплывашки; шум «вне профилей» пугает
администратора; переезд считает шлюз устройством профиля; уведомление остаётся с кнопкой рядом с новым меню.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

import pytest
from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import Generation, Member, MigrationState, Progress
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage, Flow, ProfileMonth, Total, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import links as screen_links
from awgbot.bot import errors, paging, routers, screens
from awgbot.bot.callbacks import ClientCB, Menu, NoteCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.overview import common
from awgbot.bot.keyboards.bar import steps
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Page
from awgbot.render import chat
from awgbot.render.clock import Clock
from awgbot.render.lists import page_label
from awgbot.render.overview import migration as migration_words
from awgbot.render.overview import migration_of as migration_of_words
from awgbot.render.overview import month, terms, traffic as traffic_words
from awgbot.render.overview import traffic_of as traffic_of_words
from awgbot.render.textfmt.atoms import toast_cap
from awgbot.render.textfmt.fit import Step
from awgbot.render.units import volume
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import admin, entry, who
from tests5.bot.screens.kit import view
from tests5.kit.tg import ok

UID, MID, ADM = 7, 500, 2
G = 1024 ** 3
T0 = datetime.fromisoformat("2026-09-15T12:00:00+05:00")
AT = Moment(T0.isoformat())
ZERO = Flow(rx=0, tx=0)
NETS = ("198.51.100.0/24", "203.0.113.0/24")


def _profile(n: int, *, admin_: bool = False) -> Profile:
    return Profile(id=n, name=f"P{n:03}", kind="owner", service=False, admin=admin_, state="active", participant=n,
                   device_limit=3, created_at=AT)


def _device(n: int, profile: int = 3, name: str | None = None) -> Device:
    return Device(id=n, profile=profile, holder=None, name=f"D{n:03}" if name is None else name,
                  address=f"192.0.2.{n % 250 + 1}", iface="awg0", keyed=True, gateway=False, foreign=False,
                  handover=False, pair=None, twin_of=None, visible=True, created_at=AT)


def _narrow(api: type, *names: str) -> type:
    # операция может стоять в части протокола (`peers.Ifaces`): берётся по порядку разрешения имён
    return type(api.__name__, (), {"__module__": api.__module__,
                                   **{n: next(c.__dict__[n] for c in api.__mro__ if n in c.__dict__) for n in names}})


def _people(s: Any, profiles: list[Profile]) -> None:
    s.agent.module("users", _narrow(users_api.Api, "list", "get")).answer(
        "list", Page(items=tuple(profiles), next=None)).answer_with(
        "get", lambda profile: next(p for p in profiles if int(p.id) == profile))
    s.agent.module("slots", _narrow(slots_api.Api, "list")).answer("list", [])


async def _restart(s: Any) -> None:
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))


def _dp(s: Any) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


def _shown(s: Any) -> str:
    """Тело последнего показанного экрана."""
    sent = [m for m in s.tg.sent if m.__api_method__ in ("editMessageText", "sendRichMessage")]
    assert sent, [m.__api_method__ for m in s.tg.sent]
    return sent[-1].rich_message.html


def _doors(html: str, action: str) -> list[str]:
    """Номера в данных кнопок `action` («c:traffic») по порядку."""
    return re.findall(rf'data="{action}:(\d+)"', html.partition("<table")[2])


def _rows(html: str) -> list[list[str]]:
    """Ячейки строк всех таблиц без разметки."""
    return [[re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row)]
            for row in re.findall(r"<tr>(.*?)</tr>", html)]


async def _press(s: Any, dp: Any, data: str) -> str:
    await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))
    return _shown(s)


def _gb(n: float) -> Flow:
    return Flow(rx=int(n * G), tx=0)


def _devices(s: Any, devices: dict[int, Device]) -> None:
    """`devices.get` по номеру; устройства нет в словаре — его удалили между чтениями."""
    def get(device: int) -> Device:
        if device not in devices:
            raise ApiError("failed", {"why": NO_DEVICE})
        return devices[device]
    s.agent.module("devices", _narrow(devices_api.Api, "get")).answer_with("get", get)


# ── «📊 Трафик» ──────────────────────────────────────────────────────────────

def _traffic(s: Any, months: list[ProfileMonth], total: Total) -> None:
    s.agent.module("traffic", _narrow(traffic_api.Api, "month_total", "months")).answer(
        "month_total", total).answer("months", months)


async def test_a_profile_without_traffic_and_a_gone_profile_have_no_row(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3), _profile(4)])
        _traffic(s, [ProfileMonth(profile=3, month=_gb(2), rf_month=ZERO),
                     ProfileMonth(profile=9, month=_gb(1), rf_month=ZERO),
                     ProfileMonth(profile=4, month=ZERO, rf_month=ZERO)],
                 Total(month=_gb(3), rf_devices=ZERO, rf_server=ZERO, rf_outside=0))
        await _restart(s)
        assert _doors(await _press(s, _dp(s), Menu(action="traffic").pack()), "c:traffic") == ["3"]


async def test_no_traffic_this_month_is_said_and_not_listed(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3)])
        _traffic(s, [], Total(month=ZERO, rf_devices=ZERO, rf_server=ZERO, rf_outside=0))
        await _restart(s)
        html = await _press(s, _dp(s), Menu(action="traffic_local").pack())
        assert month.EMPTY in html and _rows(html) == [[month.TOTAL, "0 ГБ"]]


def test_outside_the_profiles_is_said_from_a_hundredth_of_a_gigabyte():
    assert traffic_words.outside(traffic_words.OUTSIDE_MIN - 1) == ""
    assert traffic_words.OUTSIDE_WHY in traffic_words.outside(traffic_words.OUTSIDE_MIN)


def test_the_column_of_the_gateways_is_there_only_when_somebody_used_them():
    idle, used = month.row("A", 3 * G, 0), month.row("B", 2 * G, 2 * G)
    assert _rows(month.table([idle, used])) == [["A", "3 ГБ", ""], ["B", "2 ГБ", "🇷🇺 2 ГБ"]]
    assert _rows(month.table([idle])) == [["A", "3 ГБ"]]


async def test_sixty_one_profiles_page_without_a_lost_or_repeated_row_and_the_page_is_remembered(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    people = [_profile(n) for n in range(3, 64)]
    async with entry(sockdir, admin(UID)) as s:
        _people(s, people)
        _traffic(s, [ProfileMonth(profile=p.id, month=_gb(100 - i), rf_month=_gb(1)) for i, p in enumerate(people)],
                 Total(month=_gb(5000), rf_devices=ZERO, rf_server=_gb(61), rf_outside=G))
        await _restart(s)
        dp = _dp(s)
        seen: list[str] = []
        html = await _press(s, dp, Menu(action="traffic").pack())
        for page in range(1, 8):
            got = _doors(html, "c:traffic")
            assert 0 < len(got) <= paging.ROWS and page_label(page - 1, 7) in html
            assert view.host_problems(view.tree(html).nodes) == []
            seen += got
            html = await _press(s, dp, f"pg|traffic|0|{page % 7}|m:traffic")
        assert seen == [str(p.id) for p in people]
        last = await _press(s, dp, "pg|traffic|0|6|m:traffic")
        # та же кнопка экрана после листания — та же, последняя страница
        assert await _press(s, dp, Menu(action="traffic").pack()) == last


# ── трафик профиля ───────────────────────────────────────────────────────────

async def test_a_gone_profile_is_one_toast_and_the_link_shows_no_screen(sockdir):
    async with entry(sockdir, admin(UID)) as s:
        s.agent.module("users", _narrow(users_api.Api, "get")).refuse("get", "failed", {"why": NO_PROFILE})
        for module, api, ops in (("traffic", traffic_api.Api, ("month", "of_devices")),
                                 ("blocks", blocks_api.Api, ("devices",)), ("devices", devices_api.Api, ("list",)),
                                 ("migration", migration_api.Api, ("members", "progress")), ("slots", slots_api.Api, ("list",))):
            fake = s.agent.module(module, _narrow(api, *ops))
            for op in ops:
                fake.refuse(op, "failed", {"why": NO_PROFILE})
        await _restart(s)
        dp = _dp(s)
        for data in (ClientCB(action="traffic", client_id=9).pack(), ClientCB(action="mig", client_id=9).pack()):
            s.tg.sent.clear()
            await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))
            assert [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent] == [
                ("answerCallbackQuery", toast_cap(common.GONE[NO_PROFILE]), True)]


async def test_the_devices_of_a_profile_go_by_traffic_and_idle_ones_drop_out(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    devs = [_device(n) for n in (1, 2, 3)]
    use = {1: 1, 2: 5, 3: 0}
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3)])
        s.agent.module("traffic", _narrow(traffic_api.Api, "month", "of_devices")).answer("month", Usage(
            profile=3, limit=0, bonus=0, bonus_granted=False, month=_gb(6), period=_gb(6), rf_month=ZERO, removed=ZERO, removed_gateways=ZERO,
            resets_at=AT)).answer("of_devices", [DeviceUsage(
                device=d.id, limit=0, profile_limit=0, month=_gb(use[d.id]), period=ZERO, rf_month=ZERO,
                last_handshake=None, online=False) for d in devs])
        s.agent.module("blocks", _narrow(blocks_api.Api, "devices")).answer("devices", [])
        s.agent.module("devices", _narrow(devices_api.Api, "list")).answer("list", Page(items=tuple(devs), next=None))
        await _restart(s)
        html = await _press(s, _dp(s), ClientCB(action="traffic", client_id=3).pack())
        assert _doors(html, "d:open") == ["2", "1"]
        assert Menu(action="traffic").pack() in html and ClientCB(action="open", client_id=3).pack() in html


@pytest.mark.parametrize("gb", [2, 0])
def test_the_usage_of_removed_devices_is_a_line_of_its_own(gb):
    """Сумма строк устройств и снятых — итог профиля; снятых нет — нет и строки."""
    html = traffic_of_words.page((Step("DUMMY"),), Clock(now=T0, tz=T0.tzinfo), "DUMMY", [month.row("A", 4 * G, 0)], "", used=(4 + gb) * G, rf=0,
                                 removed=gb * G, removed_gateways=0, at=(1, 1))
    assert [r for r in _rows(html) if r[0] == traffic_of_words.REMOVED] == (
        [[traffic_of_words.REMOVED, volume(gb * G)]] if gb else [])


@pytest.mark.parametrize("devices, gateways", [(2, 7), (0, 7), (2, 0), (0, 0)])
async def test_the_usage_of_removed_gateways_is_the_next_line_past_the_total(sockdir, monkeypatch, devices, gateways):
    """Снятые шлюзы — под снятыми устройствами, каждая строка — когда не ноль; есть только они — «трафика нет» не
    говорится."""
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3)])
        s.agent.module("traffic", _narrow(traffic_api.Api, "month", "of_devices")).answer("month", Usage(
            profile=3, limit=0, bonus=0, bonus_granted=False, month=_gb(devices), period=ZERO, rf_month=ZERO,
            removed=_gb(devices), removed_gateways=_gb(gateways), resets_at=AT)).answer("of_devices", [])
        s.agent.module("blocks", _narrow(blocks_api.Api, "devices")).answer("devices", [])
        s.agent.module("devices", _narrow(devices_api.Api, "list")).answer("list", Page(items=(), next=None))
        await _restart(s)
        html = await _press(s, _dp(s), ClientCB(action="traffic", client_id=3).pack())
    want = [[name, volume(n * G)] for name, n in ((traffic_of_words.REMOVED, devices),
                                                  (traffic_of_words.REMOVED_GATEWAYS, gateways)) if n]
    assert [r for r in _rows(html) if r[0] in (traffic_of_words.REMOVED, traffic_of_words.REMOVED_GATEWAYS)] == want
    assert (month.EMPTY in html) == (not devices and not gateways)


# ── «🚚 Переезд» ─────────────────────────────────────────────────────────────

def _member(device: int, profile: int, moved: bool, *, gateway: bool = False) -> Member:
    return Member(device=device, profile=profile, gateway=gateway, moved=moved, seen=AT if moved else None)


async def test_the_overview_puts_the_lagging_first_counts_the_admin_and_not_the_gateways(sockdir, monkeypatch):
    """Профиль администратора — на своём месте по остатку (при равенстве — по имени); шлюзы — своей
    строкой: у администратора 0 из 1, профиль с одним шлюзом в составе строки не получает."""
    monkeypatch.setattr(paging, "_pages", {})
    members = [_member(1, ADM, False), _member(7, ADM, True, gateway=True), _member(2, 3, True), _member(3, 4, False),
               _member(4, 4, False), _member(5, 5, True), _member(6, 5, False), _member(8, 6, False, gateway=True)]
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(ADM, admin_=True), _profile(3), _profile(4), _profile(5), _profile(6)])
        s.agent.module("migration", _narrow(migration_api.Api, "state", "members")).answer(
            "state", MigrationState(stage="running", window=None)).answer("members", members)
        await _restart(s)
        html = await _press(s, _dp(s), Menu(action="migration").pack())
        assert _doors(html, "c:mig") == ["4", "2", "5", "3"]
        assert _rows(html) == [[migration_words.GATEWAYS, terms.progress(1, 2)]] + [[terms.moving(name, moved=done == total), migration_words.devices(done, total)]
                               for name, done, total in (("P004", 0, 2), ("P002", 0, 1), ("P005", 1, 2), ("P003", 1, 1))]


async def test_only_gateways_in_the_move_are_said_and_not_nobody(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(ADM, admin_=True)])
        s.agent.module("migration", _narrow(migration_api.Api, "state", "members")).answer(
            "state", MigrationState(stage="running", window=None)).answer(
            "members", [_member(7, ADM, False, gateway=True)])
        await _restart(s)
        html = await _press(s, _dp(s), Menu(action="migration").pack())
        assert migration_words.EMPTY not in html and _rows(html) == [[migration_words.GATEWAYS, terms.progress(0, 1)]]


async def test_nobody_in_the_move_is_said(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [])
        s.agent.module("migration", _narrow(migration_api.Api, "state", "members")).answer(
            "state", MigrationState(stage="off", window=None)).answer("members", [])
        await _restart(s)
        html = await _press(s, _dp(s), Menu(action="migration").pack())
        assert migration_words.EMPTY in html and "<table" not in html


@pytest.mark.parametrize("gateways", [(0, 0), (1, 2)])
def test_the_longest_overview_without_pages_fits_the_screen(gateways):
    changes = migration_words.params((51820, 51821), ("192.168.101.0/24", "192.168.102.0/24"), (1, 2))
    rows = [(terms.moving("Администратор", moved=False), migration_words.devices(10, 12))] * (paging.WHOLE - bool(gateways[1]))
    html = migration_words.page(steps("admin"), changes, gateways, rows, "", at=(0, 1))
    assert view.host_problems(view.tree(html).nodes) == []


def test_only_the_changing_parameters_are_named():
    assert migration_words.params(None, None, None) == ""
    port, subnet = migration_words.params((1, 2), None, None), migration_words.params(None, NETS, None)
    assert subnet and port not in subnet
    assert port.count("→") == 1


# (что отказало, отказ) — служба хоста не ответила, занята, ответа нет в срок
HOST_REFUSED = {"ifaces-host": ("ifaces_strict", "unavailable", {"via": "core"}),
                "ifaces-busy": ("ifaces_strict", "unavailable", {"via": "core", "code": "busy"}),
                "generation-timeout": ("generation", "timeout", {})}


@pytest.mark.parametrize("case", [None, *HOST_REFUSED], ids=["answered", *HOST_REFUSED])
async def test_the_host_refusing_the_window_parameters_drops_only_them(sockdir, monkeypatch, case):
    """Параметры окна — необязательная строка: отказ службы хоста убирает её, список отставших остаётся."""
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3), _profile(4)])
        fakes = {"migration": s.agent.module("migration", _narrow(migration_api.Api, "state", "members", "generation"))
                 .answer("state", MigrationState(stage="running", window="awg1"))
                 .answer("members", [_member(1, 3, False), _member(2, 4, True)])
                 .answer("generation", Generation(applied=2, target=2, pending=False)),
                 "peers": s.agent.module("peers", _narrow(peers_api.Api, "ifaces_strict")).answer("ifaces_strict", [
                     Iface(name="awg0", role="main", subnet=NETS[0], port=51820, declared=None),
                     Iface(name="awg1", role="moving", subnet=NETS[0], port=51821, declared=None)])}
        if case is not None:
            op, name, data = HOST_REFUSED[case]
            fakes["peers" if op == "ifaces_strict" else "migration"].reset(op).refuse(op, name, data)
        await _restart(s)
        html = await _press(s, _dp(s), Menu(action="migration").pack())
        assert _doors(html, "c:mig") == ["3", "4"]
        assert (migration_words.params((51820, 51821), None, None) in html) is (case is None)


async def test_another_refusal_of_the_window_parameters_is_said_and_shows_no_screen(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3)])
        s.agent.module("migration", _narrow(migration_api.Api, "state", "members")).answer(
            "state", MigrationState(stage="running", window="awg1")).answer("members", [_member(1, 3, False)])
        s.agent.module("peers", _narrow(peers_api.Api, "ifaces_strict")).refuse("ifaces_strict", "unavailable", {"why": "closed"})
        await _restart(s)
        await _dp(s).feed_update(s.bot, s.presses(UID, Menu(action="migration").pack(), mid=MID))
        assert not [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"] == [errors.toast("agent")]


async def test_a_member_device_gone_between_reads_has_no_row(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3)])
        s.agent.module("migration", _narrow(migration_api.Api, "members", "progress")).answer(
            "members", [_member(1, 3, True), _member(2, 3, False)]).answer("progress", Progress(
                profiles_done=0, profiles_total=1, devices_done=1, devices_total=2, gateways_done=0, gateways_total=0,
                moved=1, complete=False))
        _devices(s, {1: _device(1)})
        await _restart(s)
        dp = _dp(s)
        html = await _press(s, dp, ClientCB(action="mig", client_id=3).pack())
        assert _doors(html, "d:open") == ["1"] and Menu(action="migration").pack() in html


async def test_the_move_of_a_profile_lists_no_gateway_beyond_its_count(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(ADM, admin_=True)])
        s.agent.module("migration", _narrow(migration_api.Api, "members", "progress")).answer(
            "members", [_member(1, ADM, False), _member(7, ADM, True, gateway=True)]).answer("progress", Progress(
                profiles_done=0, profiles_total=1, devices_done=0, devices_total=1, gateways_done=1, gateways_total=1,
                moved=0, complete=False))
        s.agent.module("devices", _narrow(devices_api.Api, "get")).answer_with(
            "get", lambda device: _device(device, profile=ADM))
        await _restart(s)
        html = await _press(s, _dp(s), ClientCB(action="mig", client_id=ADM).pack())
        assert _doors(html, "d:open") == ["1"] and Menu(action="devices").pack() in html     # карточки у администратора нет


async def test_the_devices_of_a_moving_profile_are_read_for_the_page_on_screen(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3)])
        s.agent.module("migration", _narrow(migration_api.Api, "members", "progress")).answer(
            "members", [_member(n, 3, False) for n in range(1, 26)]).answer("progress", Progress(
                profiles_done=0, profiles_total=1, devices_done=0, devices_total=25, gateways_done=0, gateways_total=0,
                moved=0, complete=False))
        _devices(s, {n: _device(n) for n in range(1, 26)})
        await _restart(s)
        html = await _press(s, _dp(s), "pg|migration_cl|3|2|c:mig:3")
        assert _doors(html, "d:open") == [str(n) for n in range(21, 26)]
        assert [op for op, _ in s.agent.actors].count("devices.get") == 5


async def test_a_profile_without_a_device_in_the_move_is_said(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [_profile(3)])
        s.agent.module("migration", _narrow(migration_api.Api, "members", "progress")).answer("members", []).answer(
            "progress", Progress(profiles_done=0, profiles_total=0, devices_done=0, devices_total=0, gateways_done=0,
                                 gateways_total=0, moved=0, complete=False))
        await _restart(s)
        assert migration_of_words.EMPTY in await _press(s, _dp(s), ClientCB(action="mig", client_id=3).pack())


async def test_a_refused_read_shows_no_screen_of_zeros(sockdir):
    async with entry(sockdir, admin(UID)) as s:
        _people(s, [])
        s.agent.module("traffic", _narrow(traffic_api.Api, "month_total", "months")).refuse(
            "month_total", "unavailable", {"why": "closed"}).refuse("months", "unavailable", {"why": "closed"})
        await _restart(s)
        dp = _dp(s)
        await dp.feed_update(s.bot, s.presses(UID, Menu(action="traffic").pack(), mid=MID))
        assert not [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        # отказ сказан словами входа, а не потерян упавшим обработчиком
        assert [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"] == [errors.toast("agent")]


# нажатия раздела обзоров, которые человек без роли администратора может прислать из старого сообщения
OTHERS_PRESSES = [Menu(action="online").pack(), Menu(action="traffic").pack(), Menu(action="traffic_local").pack(),
                  Menu(action="migration").pack(), ClientCB(action="traffic", client_id=3).pack(),
                  ClientCB(action="mig", client_id=3).pack(), NoteCB(kind="unassigned").pack(), "pg|online|0|1"]


@pytest.mark.parametrize("role", ["client", "invited"])
@pytest.mark.parametrize("data", OTHERS_PRESSES)
async def test_a_press_of_the_overviews_by_another_role_is_a_stale_button_without_reads(sockdir, monkeypatch, role,
                                                                                         data):
    async def main(**_: Any) -> tuple[str, InlineKeyboardMarkup]:
        return "main", InlineKeyboardMarkup(inline_keyboard=[])
    monkeypatch.setattr(home, "MAINS", {role: main})
    whom = who(UID, "user") if role == "client" else who(UID, "holder", state="invited")
    async with entry(sockdir, whom) as s:
        s.tg.on("editMessageReplyMarkup", ok(True))
        await _restart(s)
        await _dp(s).feed_update(s.bot, s.presses(UID, data, mid=MID))
        assert not [op for op, _ in s.agent.actors if op.split(".")[0] in ("traffic", "migration", "devices", "users")]
        assert [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"] == [chat.STALE_MENU]


# ── кнопка уведомления и ссылки ──────────────────────────────────────────────

async def test_the_notification_button_loses_its_keyboard_and_the_list_comes_as_a_new_menu(sockdir, monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})
    async with entry(sockdir, admin(UID)) as s:
        s.agent.module("devices", _narrow(devices_api.Api, "unassigned")).answer("unassigned", [])
        s.agent.module("slots", _narrow(slots_api.Api, "list")).answer("list", [])
        s.tg.on("editMessageReplyMarkup", ok(True))
        await _restart(s)
        await _dp(s).feed_update(s.bot, s.presses(UID, NoteCB(kind="unassigned").pack(), mid=MID))
        assert [m.__api_method__ for m in s.tg.sent if m.__api_method__ != "answerCallbackQuery"][:2] == [
            "editMessageReplyMarkup", "sendRichMessage"]


@pytest.mark.parametrize(("payload", "kind", "ref"), [
    ("online", "online", 0), ("traffic", "traffic", 0), ("traffic_local", "traffic", 0), ("traffic-3", "traffic_dev", 3),
    ("traffic-3-t", "traffic_dev", 3), ("traffic_local-3", "traffic_dev", 3), ("migration", "migration", 0),
    ("migration-3", "migration_cl", 3)])
async def test_each_link_opens_a_screen_of_the_admin_only(payload, kind, ref):
    assert screen_links.parse_admin(payload) == (kind, ref)
    assert await screens.render(kind, ref, {"role": "client"}) is None
