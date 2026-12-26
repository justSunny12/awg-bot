"""Начать, завершить и отменить переезд под «🔧 Сервис»: вопрос слоем, «да» — долгим действием с итогом под меню. Вопрос
завершения называет поимённо, кто потеряет связь, после внеочередного опроса и шлюзы на прежнем аплинке; плана не узнать —
вопроса нет. Имена — одной пачкой и до действия, чужие имена экранированы, лишние — хвостом. Каждый исход и отказ
словами; исход неизвестен — без «отклонено» и «переезд продолжается»; второе касание «да» не повторяет действие;
стадия сменилась, пока экран висел, — окно, а действие не уходит; кнопка уведомления открывает вопрос новым меню.

Цена ошибки: переезд завершён без имён тех, кто потеряет связь, — люди без связи и без предупреждения; завершение или
включение исполнено дважды; администратор видит «переезд продолжается», когда исход неизвестен, и повторяет вслепую;
шлюз на прежнем аплинке теряет связь молча; имя устройства ломает разметку итога.
"""
from __future__ import annotations

import asyncio
import threading

import pytest

from awgbot.agent.devices.model import Device
from awgbot.agent.migration.model import FinishPlan, Finished, MigrationState, Progress, Started
from awgbot.agent.slots.model import OldUplink, Slot
from awgbot.agent.users.model import Profile
from awgbot.bot.callbacks import SetCB
from awgbot.proto.types import IfName, Page
from awgbot.render import chat
from awgbot.render.settings import move_acts as words
from awgbot.render.settings.terms import MIG_STALE
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import until
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import MID, NOT_MOVING, stand

KS = 3
PREPARED = MigrationState(stage="prepared", window="awg1")
RUNNING = MigrationState(stage="running", window="awg1")
ODD = "Ноутбук <дача> & «гараж»"
ODD_SHOWN = "Ноутбук &lt;дача&gt; &amp; «гараж»"
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})
AT = "2026-11-01T12:00:00+00:00"


def ask(key: str) -> SetCB:
    return SetCB(sec="mig", act="do", key=key)


def yes(key: str) -> SetCB:
    return SetCB(sec="mig", act="do", key=key + "!")


def _profile(n: int, name: str) -> Profile:
    return Profile(id=n, name=name, kind="owner", service=False, admin=False, state="active", participant=n, device_limit=3,
                   created_at=AT)


def _device(n: int, name: str, *, gateway: bool = False) -> Device:
    return Device(id=n, profile=KS, holder=None, name=name, address=f"192.0.2.{n}", iface="awg1", keyed=True,
                  gateway=gateway, foreign=False, handover=False, pair=None, twin_of=None, visible=True, created_at=AT)


def _slot(n: int, name: str) -> Slot:
    return Slot(id=n, device=100 + n, name=name, label="", link=IfName(f"awgs{n}"), lan_mode=False,  # type: ignore[arg-type]
                lan_subnets=[], replacing=False, usable=True, created_at=AT)


def _world(h, state: MigrationState = RUNNING, devices=(), *, moved: int = 0) -> None:
    mig = h.modules["migration"]
    mig.reset("state").answer("state", state)
    mig.reset("progress").answer("progress", Progress(0, 0, 0, 0, 0, 0, moved, False) if moved else NOT_MOVING)
    h.modules["devices"].reset("all").answer("all", list(devices))
    h.modules["users"].reset("list").answer("list", Page(items=(_profile(KS, "Ксюша <i>"),)))


def _plan(h, dropped=(), twinless=(), stay=()) -> None:
    h.modules["migration"].reset("finish_plan").answer(
        "finish_plan", FinishPlan(pairs=3, dropped=list(dropped), twinless=list(twinless), stay=list(stay)))


def _notes(h) -> list[str]:
    """Тексты хода и итога: обычные сообщения, не меню."""
    return [m.text for m in h.s.tg.sent
            if m.__api_method__ in ("sendMessage", "editMessageText") and getattr(m, "text", None)]


def _calls(h, op: str) -> int:
    return len(h.modules["migration"].calls_of(op))


# ── начать ───────────────────────────────────────────────────────────────────
async def test_start_asks_then_starts_once_and_says_what_was_created(sockdir):
    async with stand(sockdir) as h:
        _world(h, PREPARED, [_device(11, ODD)])
        h.modules["migration"].answer("start", Started(started=True, born=3, already=2, devices=4, profiles=2, gateways=0,
                                                       failed=[11]))
        await h.press(ask("start"))
        assert words.START_ASK in h.shown and yes("start").pack() in _card.datas(h.shown) and _calls(h, "start") == 0
        await h.press(yes("start"))
        last = _notes(h)[-1]
        assert _calls(h, "start") == 1
        assert words.started(3, 2, 2, 4, [words.name("Ксюша <i>", ODD, gateway=False)], "") == last
        assert ODD_SHOWN in last and "<i>" not in last
        assert words.START_ASK not in h.shown and yes("start").pack() not in _card.datas(h.shown)  # меню — снова раздел


async def test_nothing_created_names_at_most_five_and_tails_the_rest_to_a_snapshot(sockdir):
    async with stand(sockdir) as h:
        devices = [_device(n, f"Устройство {n}") for n in range(30, 37)]
        _world(h, PREPARED, devices)
        h.modules["migration"].answer("start", Started(started=False, born=0, already=0, devices=7, profiles=1, gateways=0,
                                                       failed=[d.id for d in devices]))
        await h.press(ask("start"))
        await h.press(yes("start"))
        last = _notes(h)[-1]
        assert "Устройство 34" in last and "Устройство 35" not in last
        assert "и ещё 2</a>" in last and "?start=list-snap-" in last and "-n\"" in last
        assert last.startswith(words.not_started([], "")[:30])


@pytest.mark.parametrize("refusal,said", [
    (("failed", {"why": "not_prepared"}), words.start_refused(words.start_why("not_prepared", {}))),
    (("failed", {"why": "resolver", "host": {"op": "x", "code": "failed", "why": "", "detail": "/etc/x: denied"}}),
     words.start_refused(words.start_why("resolver", {}))),
    (("failed", {"why": "supply", "generation": 3, "supply": 2}),
     words.start_refused(words.start_why("supply", {"generation": 3, "supply": 2}))),
    (("failed", {"why": "supply", "generation": 3, "supply": 0}),
     words.start_refused(words.start_why("supply", {"generation": 3, "supply": 0}))),
    (("failed", {"why": "unavailable"}), words.start_refused(words.start_why("unavailable", {}))),
    (("busy", {"why": "finishing"}), words.busy("finishing")),
    (("busy", {"why": "restart"}), words.busy("restart"))])
async def test_every_refusal_of_the_start_is_said_in_words(sockdir, refusal, said):
    async with stand(sockdir) as h:
        _world(h, PREPARED)
        h.modules["migration"].refuse("start", *refusal)
        await h.press(ask("start"))
        await h.press(yes("start"))
        assert _notes(h)[-1] == said and "/etc" not in said


async def test_the_supply_refusals_differ_by_whether_the_supply_was_read():
    read, unread = ({"generation": 3, "supply": n} for n in (2, 0))
    assert words.start_why("supply", read) != words.start_why("supply", unread)


@pytest.mark.parametrize("key,op", [("start", "start"), ("finish", "finish"), ("cancel", "cancel")])
@pytest.mark.parametrize("refusal", [("timeout", {}), ("failed", {"why": "interrupted"}),
                                     ("unavailable", {"why": "closed"})])
async def test_an_unknown_outcome_is_neither_refused_nor_going_on(sockdir, key, op, refusal):
    async with stand(sockdir) as h:
        _world(h, PREPARED if key == "start" else RUNNING)
        h.modules["migration"].refuse(op, *refusal)
        await h.press(ask(key))
        await h.press(yes(key))
        last = _notes(h)[-1]
        assert chat.TIMED_OUT in last or chat.INTERRUPTED in last
        for frame in (words.start_refused("x"), words.cancel_refused(3)):
            assert frame.split("\n")[0] not in last


async def test_a_second_touch_of_yes_does_not_start_twice(sockdir):
    gate = threading.Event()

    def slow():
        gate.wait(10)
        return Started(started=True, born=1, already=0, devices=1, profiles=1, gateways=0, failed=[])
    async with stand(sockdir) as h:
        _world(h, PREPARED)
        h.modules["migration"].answer_with("start", slow)
        await h.press(ask("start"))
        first = asyncio.create_task(h.press(yes("start")))
        try:
            await until(lambda: _calls(h, "start") == 1)
            await h.press(yes("start"))                    # второе касание, пока первое ждёт агента, — молча
            assert _calls(h, "start") == 1
        finally:
            gate.set()
        await first
        await h.press(yes("start"))                        # опоздавшее касание после итога — тоже устаревшее
        assert _calls(h, "start") == 1 and h.answers[-1][0] == chat.STALE_MENU


async def test_yes_without_the_question_is_a_stale_button(sockdir):
    async with stand(sockdir) as h:
        _world(h, RUNNING)
        await h.press(yes("finish"))
        assert _calls(h, "finish") == 0 and h.answers[-1][0] == chat.STALE_MENU


@pytest.mark.parametrize("state,said", [(RUNNING, words.RUNNING_STALE), (MigrationState(stage="off"), Toast.stale)])
async def test_start_on_a_stage_that_moved_on_says_the_screen_is_stale(sockdir, state, said):
    async with stand(sockdir) as h:
        _world(h, state)
        await h.press(ask("start"))
        assert h.answers[-1] == (said, True) and words.START_ASK not in h.shown


async def test_the_stage_moved_on_while_the_question_hung_the_action_is_not_sent(sockdir):
    async with stand(sockdir) as h:
        _world(h, PREPARED)
        await h.press(ask("start"))
        _world(h, RUNNING)
        await h.press(yes("start"))
        assert _calls(h, "start") == 0 and h.answers[-1] == (words.RUNNING_STALE, True)
        assert words.START_ASK not in h.shown


async def test_the_notification_button_asks_in_a_new_menu_and_leaves_the_notification(sockdir):
    async with stand(sockdir) as h:
        _world(h, PREPARED)
        h.modules["migration"].answer("start", Started(started=True, born=1, already=0, devices=1, profiles=1, gateways=0,
                                                       failed=[]))
        h.s.tg.sent.clear()
        await h.press(ask("start"), mid=MID + 1)
        assert not [m for m in h.s.tg.sent if getattr(m, "message_id", None) == MID + 1]
        assert words.START_ASK in h.shown and len(_card.bodies(h.s)) == 1
        await h.press(yes("start"), mid=MID + 2)            # новое меню — живое: «да» с него
        assert _calls(h, "start") == 1


async def test_the_notification_button_when_moving_already_only_says_so(sockdir):
    async with stand(sockdir) as h:
        _world(h, RUNNING)
        h.s.tg.sent.clear()
        await h.press(ask("start"), mid=MID + 1)
        assert h.answers == [(words.RUNNING_STALE, True)] and not _card.bodies(h.s)


# ── завершить ────────────────────────────────────────────────────────────────
async def test_the_finish_question_names_who_loses_access_after_a_poll(sockdir):
    async with stand(sockdir) as h:
        _world(h, RUNNING, [_device(11, ODD), _device(12, "Планшет")])
        _plan(h, dropped=[11, 99], twinless=[12])
        await h.press(ask("finish"))
        shown = h.shown
        assert words.FINISH_ASK in shown and ODD_SHOWN in shown and "Ксюша &lt;i&gt;" in shown and "<i>" not in shown
        assert "(2):" in shown and words.NAMELESS in shown and "Планшет" in shown and yes("finish").pack() in _card.datas(shown)
        assert len(h.modules["traffic"].calls_of("poll_now")) == 1 and _calls(h, "finish_plan") == 1
        assert len(h.modules["devices"].calls_of("all")) == 1 and h.modules["slots"].calls_of("list") == []


async def test_a_device_born_during_the_poll_is_named_in_the_finish_question(sockdir):
    async with stand(sockdir) as h:
        _world(h)
        _plan(h, [11])

        def born() -> None:                                 # опрос идёт секунды: за это время завели устройство
            h.modules["devices"].reset("all").answer("all", [_device(11, "Новое")])
        h.modules["traffic"].reset("poll_now").answer_with("poll_now", born)
        await h.press(ask("finish"))
        assert words.name("Ксюша <i>", "Новое", gateway=False) in h.shown


async def test_who_loses_access_is_counted_by_the_plan_even_without_a_record(sockdir):
    async with stand(sockdir) as h:
        _world(h, devices=[_device(11, "Телефон")])
        _plan(h, [11, 12], [13], [14])
        await h.press(ask("finish"))
        assert h.shown.count(words.NAMELESS) == 3 and "(2):" in h.shown and h.shown.count("(1):") == 2
        assert yes("finish").pack() in _card.datas(h.shown)


async def test_those_who_get_no_new_configuration_are_named(sockdir):
    async with stand(sockdir) as h:
        _world(h, devices=[_device(14, ODD)])
        _plan(h, stay=[14])
        await h.press(ask("finish"))
        assert ODD_SHOWN in h.shown and "(1)" in h.shown


async def test_more_than_twenty_are_tailed_to_the_list_and_to_a_snapshot(sockdir):
    async with stand(sockdir) as h:
        many = [_device(n, f"Т{n}") for n in range(30, 55)]
        _world(h, RUNNING, many)
        _plan(h, dropped=[d.id for d in many], twinless=[d.id for d in many])
        await h.press(ask("finish"))
        shown, doors = h.shown, _card.datas(h.shown)
        assert "go:list-migdrop" in doors and any(d.startswith("go:list-snap-") for d in doors)
        assert "Т49" in shown and "Т50" not in shown and "и ещё 5" in shown


async def test_long_names_are_fewer_than_twenty_so_the_question_fits_the_screen(sockdir):
    async with stand(sockdir) as h:
        long = "Д" * 40
        many = [_device(n, f"{long}{n}") for n in range(30, 55)]
        _world(h, RUNNING, many)
        _plan(h, dropped=[d.id for d in many])
        await h.press(ask("finish"))
        assert 0 < h.shown.count(long) < 20 and "go:list-migdrop" in _card.datas(h.shown)


async def test_a_gateway_on_the_old_uplink_is_named_in_the_finish_question(sockdir):
    async with stand(sockdir) as h:
        _world(h, RUNNING)
        _plan(h)
        h.modules["slots"].reset("old_uplink").answer("old_uplink", [OldUplink(slot=2)])
        h.modules["slots"].reset("list").answer("list", [_slot(1, "Другой"), _slot(2, "NAS <1>")])
        await h.press(ask("finish"))
        assert "NAS &lt;1&gt;" in h.shown and "Другой" not in h.shown


async def test_a_silent_poll_leaves_the_plan_by_the_last_marks(sockdir):
    async with stand(sockdir) as h:
        _world(h, RUNNING, [_device(11, ODD)])
        _plan(h, dropped=[11])
        h.modules["traffic"].reset("poll_now").refuse("poll_now", *HOST_DOWN)
        await h.press(ask("finish"))
        assert ODD_SHOWN in h.shown and yes("finish").pack() in _card.datas(h.shown)


@pytest.mark.parametrize("refusal", [HOST_DOWN, ("timeout", {})])
async def test_no_plan_no_question(sockdir, refusal):
    async with stand(sockdir) as h:
        _world(h, RUNNING)
        h.modules["migration"].reset("finish_plan").refuse("finish_plan", *refusal)
        await h.press(ask("finish"))
        assert h.answers[-1] == (words.NO_PLAN, True) and not _card.bodies(h.s)
        await h.press(yes("finish"))
        assert _calls(h, "finish") == 0


@pytest.mark.parametrize("key", ["finish", "cancel"])
async def test_finish_or_cancel_when_not_moving_says_the_screen_is_stale(sockdir, key):
    async with stand(sockdir) as h:
        _world(h, PREPARED)
        await h.press(ask(key))
        assert h.answers[-1] == (MIG_STALE, True) and _calls(h, "finish_plan") == 0


async def test_the_names_of_the_outcome_are_read_before_the_finish(sockdir):
    """Двойники, которых назвало завершение, после него уже могли пропасть: имена — из записей до действия."""
    async with stand(sockdir) as h:
        _world(h, RUNNING)
        mig = h.modules["migration"]
        h.modules["devices"].reset("all").answer_with("all", lambda: [] if mig.calls_of("finish") else [_device(11, ODD)])
        _plan(h, dropped=[11])
        mig.answer("finish", Finished(pairs=5, dropped=[11], failed=[], promoted="awg1", restart_at=AT))
        await h.press(ask("finish"))
        await h.press(yes("finish"))
        last = _notes(h)[-1]
        assert ODD_SHOWN in last and last.startswith("✅") and _calls(h, "finish") == 1


@pytest.mark.parametrize("done,frame", [
    (Finished(pairs=5, dropped=[], failed=[], promoted="awg1", restart_at=AT, generation_next=True),
     words.finished(5, (0, [], ""), restart=True, generation_next=True)),
    (Finished(pairs=1, dropped=[], failed=[11], promoted=None),
     words.partial(1, (1, [words.name("Ксюша <i>", ODD, gateway=False)], ""), (0, [], ""))),
    (Finished(pairs=2, dropped=[], failed=[], promoted=None), words.unpromoted(2, (0, [], "")))])
async def test_every_outcome_of_the_finish_is_said(sockdir, done, frame):
    async with stand(sockdir) as h:
        _world(h, RUNNING, [_device(11, ODD)])
        h.modules["migration"].answer("finish", done)
        await h.press(ask("finish"))
        await h.press(yes("finish"))
        assert _notes(h)[-1] == frame


def test_the_count_of_removed_configurations_agrees_with_its_number():
    one, few, lots = (words.finished(n, (0, [], ""), restart=False, generation_next=False).split("\n")[0] for n in (1, 3, 5))
    assert len({one.split()[-4], few.split()[-4], lots.split()[-4]}) == 3


@pytest.mark.parametrize("key,refusal,said", [
    ("finish", ("busy", {"why": "cancelling"}), words.busy("cancelling")),
    ("finish", ("failed", {"why": "not_running"}), words.not_running()),
    ("cancel", ("failed", {"why": "not_running"}), words.not_running()),
    ("cancel", ("failed", {"why": "blocked", "generation": 3}), words.cancel_refused(3)),
    ("cancel", ("busy", {"why": "starting"}), words.busy("starting"))])
async def test_every_refusal_of_finish_and_cancel_is_said_in_words(sockdir, key, refusal, said):
    async with stand(sockdir) as h:
        _world(h, RUNNING)
        h.modules["migration"].refuse(key, *refusal)
        await h.press(ask(key))
        await h.press(yes(key))
        assert _notes(h)[-1] == said


# ── отменить ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("moved", [0, 1, 4])
async def test_cancel_says_how_many_moved_already_and_after(sockdir, moved):
    async with stand(sockdir) as h:
        _world(h, RUNNING, moved=moved)
        h.modules["migration"].answer("cancel", moved)
        await h.press(ask("cancel"))
        assert words.cancel_layer(moved)[1] in h.shown
        await h.press(yes("cancel"))
        assert _notes(h)[-1] == words.cancelled(moved) and _calls(h, "cancel") == 1
        assert h.modules["devices"].calls_of("all") == []              # итог отмены имён не называет


def test_one_moved_and_many_moved_are_said_differently():
    assert len({words.cancel_layer(n)[1] for n in (0, 1, 2)}) == 3 and words.cancelled(0) != words.cancelled(2)
