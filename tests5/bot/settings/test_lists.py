"""Списки переезда под «🔧 Сервис»: кто не переехал, кто успел переехать до отмены, кто потеряет связь. Имена — одной пачкой
по всем записям устройств; пропавшее между чтениями — без строки; переезд кончился — нажатию окно, ссылке экран; страница
помнится; чужие имена экранированы.

Цена ошибки: администратор завершает переезд, не узнав, кто потеряет связь; строка ведёт в карточку скрытого двойника;
список падает из-за устройства, удалённого между чтениями; имя устройства ломает разметку экрана.
"""
from __future__ import annotations

from awgbot.agent.devices.model import Device
from awgbot.agent.migration.model import FinishPlan, Member, MigrationState
from awgbot.agent.users.model import Profile
from awgbot.bot.callbacks import DeviceCB, PageCB, SetCB
from awgbot.proto.types import Page
from awgbot.render import device_label
from awgbot.render.lists import page_label
from awgbot.render.profiles.roster import NO_OWNER
from awgbot.render.settings import move_lists as words
from awgbot.render.settings.terms import MIG_IDLE, MIG_STALE
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import stand

ADM, KS, SERVICE = 2, 3, 1
RUNNING = MigrationState(stage="running", window="awg1")
ODD = "Ноутбук <дача> & «гараж»"
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})


def _profile(n: int, name: str, *, admin: bool = False) -> Profile:
    return Profile(id=n, name=name, kind="owner", service=False, admin=admin, state="active", participant=n, device_limit=3,
                   created_at="2026-09-01T12:00:00+05:00")


def _device(n: int, name: str, profile: int = KS, *, visible: bool = True, twin_of: int | None = None,
            keyed: bool = True) -> Device:
    return Device(id=n, profile=profile, holder=None, name=name, address=f"192.0.2.{n}", iface="awg1", keyed=keyed,
                  gateway=False, foreign=False, handover=False, pair=twin_of, twin_of=twin_of, visible=visible,
                  created_at="2026-09-15T12:00:00+05:00")


def _member(n: int, profile: int = KS, *, moved: bool = False, gateway: bool = False) -> Member:
    return Member(device=n, profile=profile, gateway=gateway, moved=moved, seen=None)


def _world(h, *, state=RUNNING, members=(), orphans=(), dropped=(), devices=()) -> None:
    mig = h.modules["migration"]
    mig.reset("state").answer("state", state).reset("members").answer("members", list(members))
    mig.reset("orphans").answer("orphans", list(orphans))
    mig.reset("finish_plan").answer("finish_plan", FinishPlan(pairs=0, dropped=list(dropped), twinless=[], stay=[]))
    h.modules["devices"].reset("all").answer("all", list(devices))
    h.modules["users"].reset("list").answer("list", Page(items=(_profile(ADM, "", admin=True), _profile(KS, "Ксюша <i>"))))


def _door(n: int) -> str:
    return DeviceCB(action="open", device_id=n).pack()


async def test_the_not_moved_are_listed_with_doors_and_owners_from_one_read_of_names(sockdir):
    async with stand(sockdir) as h:
        _world(h, members=[_member(10, moved=True), _member(11), _member(12, ADM, gateway=True), _member(13, SERVICE)],
               devices=[_device(10, "Телефон"), _device(11, ODD), _device(12, "Шлюз", ADM),
                        _device(13, "", SERVICE, keyed=False)])
        await h.press("set:mig:do:pending:")                     # те же данные, что у кнопки прежнего выпуска
        doors = _card.datas(h.shown)
        assert [d for d in doors if d.startswith("d:")] == [_door(11), _door(12), _door(13)]
        assert "Ноутбук &lt;дача&gt; &amp; «гараж»" in h.shown and "Ксюша &lt;i&gt;" in h.shown and "<i>" not in h.shown
        assert f"{device_label.GATEWAY} Шлюз" in h.shown and NO_OWNER in h.shown
        assert device_label.title("", keyed=False, address="192.0.2.13") in h.shown
        assert "Телефон" not in h.shown
        assert len(h.modules["devices"].calls_of("all")) == 1 and len(h.modules["users"].calls_of("list")) == 1
        assert h.answers == [("", False)]


async def test_a_device_gone_between_reads_has_no_row(sockdir):
    async with stand(sockdir) as h:
        _world(h, members=[_member(11), _member(14)], devices=[_device(11, "Ноутбук")])
        await h.press(SetCB(sec="mig", act="do", key="pending"))
        assert "Ноутбук" in h.shown and _door(11) in _card.datas(h.shown) and _door(14) not in _card.datas(h.shown)


async def test_nobody_left_says_so_without_a_table(sockdir):
    async with stand(sockdir) as h:
        _world(h, members=[_member(11, moved=True)], devices=[_device(11, "Ноутбук")])
        await h.press(SetCB(sec="mig", act="do", key="pending"))
        assert words.ALL_MOVED in h.shown and "<table" not in h.shown


async def test_twins_left_after_cancel_are_named_without_doors(sockdir):
    """Двойник людям скрыт: среди видимых записей его нет, имя — из всех записей."""
    async with stand(sockdir) as h:
        _world(h, state=MigrationState(stage="off", window="awg1"), orphans=[20],
               devices=[_device(11, "Телефон", visible=True), _device(20, "Телефон <2>", visible=False, twin_of=11)])
        await h.press(SetCB(sec="mig", act="do", key="orphans"))
        assert "Телефон &lt;2&gt;" in h.shown and "Ксюша &lt;i&gt;" in h.shown
        assert not [d for d in _card.datas(h.shown) if d.startswith("d:")] and h.answers == [("", False)]


async def test_a_press_after_the_migration_ended_says_the_screen_is_stale(sockdir):
    async with stand(sockdir) as h:
        _world(h, state=MigrationState(stage="off"), devices=[_device(11, "Ноутбук")])
        shown = len(_card.bodies(h.s))
        for key in ("pending", "dropping"):
            await h.press(SetCB(sec="mig", act="do", key=key))
        assert h.answers == [(MIG_STALE, True)] * 2 and len(_card.bodies(h.s)) == shown
        assert h.modules["migration"].calls_of("finish_plan") == []


async def test_who_loses_access_is_read_from_the_finish_plan_after_a_poll(sockdir):
    async with stand(sockdir) as h:
        _world(h, dropped=[11, 15], devices=[_device(11, ODD), _device(12, "Телефон")])
        await h.press(SetCB(sec="mig", act="do", key="dropping"))
        assert [d for d in _card.datas(h.shown) if d.startswith("d:")] == [_door(11)] and "Телефон" not in h.shown
        assert len(h.modules["traffic"].calls_of("poll_now")) == 1
        assert len(h.modules["migration"].calls_of("finish_plan")) == 1


async def test_turning_a_page_does_not_poll_the_host_again(sockdir):
    async with stand(sockdir) as h:
        devices = [_device(n, f"Устройство {n}") for n in range(20, 45)]
        _world(h, dropped=[d.id for d in devices], devices=devices)
        await h.press(SetCB(sec="mig", act="do", key="dropping"))
        turn = [d for d in _card.datas(h.shown) if d.startswith("pg|")][-1]              # «Дальше»
        await h.press(turn)
        assert "Устройство 30" in h.shown and "Устройство 20" not in h.shown
        assert len(h.modules["traffic"].calls_of("poll_now")) == 1
        assert len(h.modules["migration"].calls_of("finish_plan")) == 2


async def test_a_silent_host_service_leaves_the_plan_by_the_last_poll(sockdir):
    """Опрос не удался — план по прежним отметкам: администратору есть что показать."""
    async with stand(sockdir) as h:
        _world(h, dropped=[11], devices=[_device(11, ODD)])
        h.modules["traffic"].reset("poll_now").refuse("poll_now", *HOST_DOWN)
        await h.press(SetCB(sec="mig", act="do", key="dropping"))
        assert _door(11) in _card.datas(h.shown) and h.answers == [("", False)]


async def test_a_refused_poll_goes_to_the_entry_without_the_list(sockdir):
    async with stand(sockdir) as h:
        _world(h, dropped=[11], devices=[_device(11, ODD)])
        shown = len(_card.bodies(h.s))
        h.modules["traffic"].reset("poll_now").refuse("poll_now", "denied", {})
        await h.press(SetCB(sec="mig", act="do", key="dropping"))
        assert h.modules["migration"].calls_of("finish_plan") == [] and len(_card.bodies(h.s)) == shown


async def test_the_link_opens_who_loses_access_and_says_when_nothing_is_moving(sockdir):
    async with stand(sockdir) as h:
        _world(h, state=MigrationState(stage="off"))
        await h.say("/start list-migdrop")
        assert MIG_IDLE in h.shown and h.modules["migration"].calls_of("finish_plan") == []
        _world(h, dropped=[11], devices=[_device(11, ODD)])
        await h.say("/start list-migdrop")
        assert _door(11) in _card.datas(h.shown) and MIG_IDLE not in h.shown


async def test_pages_are_turned_and_remembered(sockdir):
    async with stand(sockdir) as h:
        many = range(30, 43)
        _world(h, members=[_member(n) for n in many], devices=[_device(n, f"Устройство {n}") for n in many])
        opens = SetCB(sec="mig", act="do", key="pending")
        await h.press(opens)
        assert page_label(0, 2) in h.shown and _door(42) not in _card.datas(h.shown)
        await h.press(PageCB(screen="mig_pending", ref=0, page=1, back=opens.pack()))
        assert page_label(1, 2) in h.shown and _door(42) in _card.datas(h.shown)
        await h.press(opens)
        assert page_label(1, 2) in h.shown
        h.modules["migration"].reset("members").answer("members", [])         # список сократился — страница зажата
        await h.press(opens)
        assert words.ALL_MOVED in h.shown

