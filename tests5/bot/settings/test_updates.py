"""«⬆️ Обновления»: открытие рисует память сразу и проверяет выпуски, экран перечитан после проверки на том же месте,
если человек не ушёл; идёт ход — не проверяет; кнопка одна — повтор или ход; шлюзы — по фактам хода; список изменений
режется под предел сообщения; тумблер, срок, ссылка и дверь — без проверки; вход с уведомления — новым меню.

Цена ошибки: экран висит, пока молчит GitHub; проверка ложится на экран, который человек уже открыл; две кнопки разом
или кнопка хода к выпуску, на который не встать; шлюз «на выпуске», когда он не обновился; экран длиннее предела —
Telegram его не покажет.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from typing import get_args

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import (POLL_SCHEDULE, Blocked, Checked, FleetGw, GwStep, Installed, Obstacle, ObstacleWhy, Plan, Run,
                                        Skipped, UpdatesState)
from awgbot.bot.callbacks import Menu, SetCB, UpdateCB
from awgbot.bot.keyboards.settings import fleet
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.render import hosts as host_words
from awgbot.render.gateways import terms as gw_words
from awgbot.render.settings import updates as words
from awgbot.render.textfmt.atoms import TEXT_MAX
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import GATEWAYS, MID, stand

SERVED = {"updates": (updates_api.Api, ("state", "installed", "plan", "run", "gateways", "check", "mute")),
          "slots": (slots_api.Api, ("channels",))}
NOW = "2026-11-01T11:58:00+00:00"
IDLE = UpdatesState(available="", muted=False, checked=NOW, skipped=[])
FOUND = replace(IDLE, available="v5.0.1")
HAS = Installed(version="5.0.0", digest="sha256:" + "ab" * 32, release_build=True, generation=1)
PLAN = Plan(release="v5.0.0", tag="", body="", goal="", server="5.0.0", settled=True, wait=None, expect=None, blocked=None, obstacles=[])
AIM = replace(PLAN, tag="v5.0.1", body="DUMMY changes", goal="v5.0.1")
LEVEL = replace(PLAN, goal="v5.0.0")                       # есть шлюзы ниже сервера, выпуска новее нет
LEVEL_FIRST = replace(AIM, goal="v5.0.0")                  # и выпуск новее есть
OPEN = SetCB(sec=kb.UPDATES)
ROOT = "updates"


def gw(slot: int, version: str = "5.0.0", *, online: bool = True, release: bool = True, step: GwStep | None = None) -> FleetGw:
    return FleetGw(slot=slot, version=version, online=online, active=slot == 1, release=release,
                   participant=online and release, step=step)


def run(state: str, tag: str = "v5.0.1", **kw) -> Run:
    return Run(**{"id": "7", "tag": tag, "prev": "v5.0.0", "state": state, "at": NOW, "steps": [], "undo": 0, "n": 0,
                  "total": 2, "failed_main": False, "failed_slot": None, "reason": None, "revert_failed_main": False,
                  "revert_failed": [], "reason_main": None, "main_undone": False, "restored": False, "server_step": None, **kw})


def answers(*, state=IDLE, plan=PLAN, the_run=None, fleet=(), checked=Checked(target=None, failed=False)):
    return {"updates": {"state": state, "installed": HAS, "plan": plan, "run": the_run, "gateways": list(fleet),
                        "check": checked, "mute": None},
            "slots": {"channels": []}}


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


async def test_the_screen_comes_at_once_and_is_reread_after_the_check(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM)) as h:
        await h.press(OPEN)
        shown = _card.bodies(h.s)
        assert words.CHECKING in shown[-2] and words.CHECKING not in shown[-1]
        assert len(h.modules[ROOT].calls_of("check")) == 1 and h.answers == [("", False)]
        assert UpdateCB(action=fleet.BEGIN, tag="v5.0.1").pack() in _datas(h)


@pytest.mark.parametrize("bad", ["failed", "refused"])
async def test_a_check_that_did_not_work_is_said_and_the_rest_is_from_memory(sockdir, bad):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM,
                                                             checked=Checked(target=None, failed=True))) as h:
        if bad == "refused":
            h.modules[ROOT].reset("check").refuse("check", "unavailable", {"via": "core", "why": "io"})
        await h.press(OPEN)
        assert words.FAILED in h.shown and words.available("v5.0.1") not in h.shown
        assert UpdateCB(action=fleet.BEGIN, tag="v5.0.1").pack() in _datas(h)


async def test_a_person_who_moved_on_keeps_the_screen_they_opened(sockdir):
    gate, entered = threading.Event(), threading.Event()

    def slow():
        entered.set()
        gate.wait(10)
        return Checked(target=None, failed=False)
    async with stand(sockdir, served=SERVED, answers=answers()) as h:
        h.modules[ROOT].reset("check").answer_with("check", slow)
        press = asyncio.create_task(h.press(OPEN))
        await asyncio.to_thread(entered.wait, 10)
        await h.press(SetCB(sec=kb.MONITOR))
        opened = h.shown
        gate.set()
        await press
        assert h.shown == opened and words.LAST not in opened


async def test_while_a_run_goes_there_is_no_check_and_no_button(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM, the_run=run("running"))) as h:
        await h.press(OPEN)
        assert h.modules[ROOT].calls_of("check") == [] and words.CHECKING not in h.shown
        assert words.running("v5.0.1") in h.shown
        assert not {UpdateCB(action=fleet.RETRY).pack(), UpdateCB(action=fleet.BEGIN, tag="v5.0.1").pack()} & set(_datas(h))


@pytest.mark.parametrize("the_run, state, want", [
    (run("rolled_back", "5.0.1"), FOUND, "retry"),                     # та же цель, записанная без «v»
    (run("rolled_back", "v5.0.0.1"), FOUND, "go"),                     # доступна новее отменённой
    (run("rollback_failed"), FOUND, "retry"),
    (None, FOUND, "go"),
    (None, IDLE, ""),
])
async def test_one_button_at_most(sockdir, the_run, state, want):
    async with stand(sockdir, served=SERVED, answers=answers(state=state, plan=AIM if state.available else PLAN,
                                                             the_run=the_run)) as h:
        await h.press(OPEN)
        got = [d for d in _datas(h) if d.startswith("upd:")]
        assert got == ({"retry": [UpdateCB(action=fleet.RETRY).pack()],
                        "go": [UpdateCB(action=fleet.BEGIN, tag="v5.0.1").pack()], "": []}[want])


@pytest.mark.parametrize("the_run", [None, run("done"), run("rolled_back")], ids=["no-run", "done", "cancelled"])
@pytest.mark.parametrize("state, plan", [(IDLE, LEVEL), (FOUND, LEVEL_FIRST)], ids=["nothing-newer", "newer"])
async def test_gateways_behind_the_server_are_levelled_first(sockdir, the_run, state, plan):
    """Сам сервер отставший шлюз не обновляет, а к выпуску новее с ним не начать: кнопка — к версии сервера, о выпуске
    новее — строкой; обещание обновить сервер AWG и чужой список изменений здесь были бы неправдой."""
    served = answers(state=state, plan=plan, the_run=the_run, fleet=[gw(1), gw(2, "4.9.0")])
    async with stand(sockdir, served=SERVED, answers=served) as h:
        await h.press(OPEN)
        assert [d for d in _datas(h) if d.startswith("upd:")] == [UpdateCB(action=fleet.BEGIN, tag="v5.0.0").pack()]
        shown = h.shown
        assert words.late(1) in shown and words.ORDER_LATE in shown and words.ORDER not in shown
        assert words.arrow("4.9.0", "v5.0.0") in shown and "DUMMY changes" not in shown
        assert (words.available_after("v5.0.1") in shown) is (state is FOUND)
        assert words.available("v5.0.1") not in shown


async def test_a_cancelled_levelling_is_repeated_by_the_retry(sockdir):
    served = answers(state=FOUND, plan=LEVEL_FIRST, the_run=run("rolled_back", "v5.0.0"), fleet=[gw(1), gw(2, "4.9.0")])
    async with stand(sockdir, served=SERVED, answers=served) as h:
        await h.press(OPEN)
        assert [d for d in _datas(h) if d.startswith("upd:")] == [UpdateCB(action=fleet.RETRY).pack()]
        assert words.late(1) not in h.shown and "DUMMY changes" not in h.shown


async def test_a_blocked_target_has_no_button_and_an_unknown_one_is_named(sockdir):
    blocked = replace(AIM, blocked=Blocked(why="migration_generation", tag="v5.0.1", generation=2, release_generation=3))
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=blocked)) as h:
        await h.press(OPEN)
        assert words.blocked("v5.0.1") in h.shown and not [d for d in _datas(h) if d.startswith("upd:")]
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND)) as h:
        h.modules[ROOT].reset("plan").refuse("plan", "unavailable", {"via": "core", "why": "io"})
        await h.press(OPEN)
        assert words.unknown("v5.0.1") in h.shown and not [d for d in _datas(h) if d.startswith("upd:")]


@pytest.mark.parametrize("the_run, plan, state", [(None, AIM, FOUND), (run("rolled_back"), AIM, FOUND), (run("rollback_failed"), PLAN, IDLE)],
                         ids=["start", "retry", "rollback-failed"])
async def test_a_fleet_out_of_order_has_no_button_and_names_who_and_why(sockdir, the_run, plan, state):
    bad = replace(plan, obstacles=[Obstacle(slot=1, why="offline", version="5.0.0"), Obstacle(slot=2, why="build", version="5.0.0+dev")])
    slots = [GATEWAYS[0], replace(GATEWAYS[1], name="<b>gw2</b>")]
    fleet_ = [gw(1, "5.0.0", online=False), gw(2, "5.0.0+dev", release=False)]
    served = {**answers(state=state, plan=bad, the_run=the_run, fleet=fleet_), "slots": {"list": slots, "channels": []}}
    async with stand(sockdir, served=SERVED, answers=served) as h:
        await h.press(OPEN)
        shown = h.shown
        assert not [d for d in _datas(h) if d.startswith("upd:")], "кнопка обещает ход, который агент не начнёт"
        assert host_words.not_ready("" if the_run is not None and the_run.state == "rollback_failed" else "v5.0.1", ["", ""])[0] in shown
        assert "не на связи" in shown and "&lt;b&gt;gw2" in shown and "<b>gw2" not in shown
        assert shown.count("собран не из выпуска") == 1, "один шлюз назван двумя строками"
        assert words.ORDER not in shown


def test_every_obstacle_has_words_and_a_long_list_is_counted():
    assert set(host_words.OBSTACLES) == set(get_args(ObstacleWhy))
    said = {why: host_words.obstacle("gw", why, "5.0.0", "1.12") for why in host_words.OBSTACLES}
    assert len(set(said.values())) == len(said) and "1.12" in said["offline"] and "5.0.0" in said["version"]
    assert host_words.obstacle("gw", "offline", "") == "gw " + host_words.OBSTACLES["offline"].format(seen="")
    assert "  " not in host_words.obstacle("gw", "build", ""), "версии не узнать — сказано словами"
    assert len(host_words.not_ready("v5.0.1", ["a"])) == 1
    many = host_words.not_ready("v5.0.1", [f"gw{n}" for n in range(host_words.OBSTACLES_SHOWN + 5)])
    assert len(many) == host_words.OBSTACLES_SHOWN + 2 and "5" in many[-1]


async def test_gateway_rows_say_what_is_known(sockdir):
    slots = [GATEWAYS[0], replace(GATEWAYS[1], name="<b>gw2</b>", usable=False),
             replace(GATEWAYS[0], id=3, name="gw3"), replace(GATEWAYS[0], id=4, name="gw4")]
    fleet_ = [gw(1, "5.0.0", online=False), gw(2, "4.0.0"), gw(3, ""), gw(4, "5.0.0+dev", release=False)]
    async with stand(sockdir, served=SERVED, answers={**answers(state=FOUND, plan=AIM, fleet=fleet_),
                                                      "slots": {"list": slots, "channels": []}}) as h:
        await h.press(OPEN)
        shown = h.shown
        assert gw_words.OTHER_LINE in shown and "&lt;b&gt;gw2" in shown and "<b>gw2" not in shown
        assert words.UNKNOWN in shown
        assert words.other_build("", "", "5.0.0+dev").split(": ", 1)[1] in shown
        assert len(h.modules["slots"].calls_of("channels")) >= 1


@pytest.mark.parametrize("fleet_, late", [
    ((gw(1), gw(2)), 0), ((gw(1), gw(2, "4.9.0", online=False)), 1), ((gw(1, "4.9.0"), gw(2, "4.9.0")), 2),
    ((gw(1), gw(2, "")), 0), ((gw(1, "5.0.1"), gw(2)), 0), ((gw(1), gw(60, "4.9.0")), 0)],
    ids=["all-new", "one-away", "both", "unknown", "newer", "removed"])
@pytest.mark.parametrize("failed", [False, True])
async def test_gateways_behind_the_server_are_told_instead_of_up_to_date(sockdir, fleet_, late, failed):
    """«Версия актуальна» над отставшим шлюзом — неправда: администратор закрыл бы экран, не дочитав до строки шлюза."""
    async with stand(sockdir, served=SERVED, answers=answers(fleet=fleet_, checked=Checked(target=None, failed=failed))) as h:
        await h.press(OPEN)
        shown = h.shown
    assert (words.OK in shown) is (not late and not failed) and (words.FAILED in shown) is failed
    assert all((words.late(n) in shown) is (n == late) for n in (1, 2))


@pytest.mark.parametrize("the_run, state, plan", [(None, FOUND, AIM), (run("running"), FOUND, AIM), (run("rollback_failed"), IDLE, PLAN)],
                         ids=["target", "running", "rollback-failed"])
async def test_a_target_or_a_run_is_told_first(sockdir, the_run, state, plan):
    async with stand(sockdir, served=SERVED, answers=answers(state=state, plan=plan, the_run=the_run, fleet=(gw(1, "4.9.0"),))) as h:
        await h.press(OPEN)
        assert words.late(1) not in h.shown


async def test_channels_are_not_read_when_every_gateway_is_online(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM, fleet=[gw(1), gw(2)])) as h:
        await h.press(OPEN)
        assert h.modules["slots"].calls_of("channels") == []


async def test_many_gateways_and_a_long_changelog_fit_one_message(sockdir):
    slots = [replace(GATEWAYS[0], id=n, name=f"Шлюз номер {n} с длинным именем", label=f"площадка {n}") for n in range(1, 16)]
    body = "\n".join(f"- пункт номер {n} с подробным текстом" for n in range(400))
    async with stand(sockdir, served=SERVED, answers={**answers(state=FOUND, plan=replace(AIM, body=body),
                                                                fleet=[gw(n, online=n % 2 == 0) for n in range(1, 16)]),
                                                      "slots": {"list": slots, "channels": []}}) as h:
        await h.press(OPEN)
        shown = h.shown
        assert words.visible(shown) <= TEXT_MAX and words.more(5) in shown and "площадка 11" not in shown
        assert "releases/tag/v5.0.1" in shown and "пункт номер 399" not in shown


async def test_skipped_releases_are_named_up_to_three(sockdir):
    many = [Skipped(tag=f"v5.0.{n}", why="no_meta") for n in range(2, 7)]
    async with stand(sockdir, served=SERVED, answers=answers(state=replace(FOUND, skipped=many), plan=AIM)) as h:
        await h.press(OPEN)
        assert words.skipped([s.tag for s in many])[1] in h.shown and "v5.0.3" not in h.shown


@pytest.mark.parametrize("val, muted", [(kb.OFF, True), (kb.ON, False)])
async def test_the_toggle_carries_the_wanted_position_and_does_not_check(sockdir, val, muted):
    async with stand(sockdir, served=SERVED, answers=answers()) as h:
        await h.press(SetCB(sec=kb.UPDATES, act="do", key="mute", val=val))
        assert h.modules[ROOT].calls_of("mute") == [{"on": muted}] and h.modules[ROOT].calls_of("check") == []


async def test_a_toggle_without_a_position_is_stale(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers()) as h:
        await h.press(SetCB(sec=kb.UPDATES, act="do", key="mute"))
        assert h.modules[ROOT].calls_of("mute") == [] and h.answers[-1][1]


async def test_the_schedule_is_picked_in_a_layer_without_a_check(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers()) as h:
        await h.press(SetCB(sec=kb.UPDATES, act="pick", key=POLL_SCHEDULE.key))
        assert words.schedule_layer("day") in h.shown
        await h.press(SetCB(sec=kb.UPDATES, act="pick", key=POLL_SCHEDULE.key, val="week"))
        assert h.written == [(POLL_SCHEDULE.key, "week")] and h.modules[ROOT].calls_of("check") == []
        assert h.answers[-1][0] == words.schedule_said("week")


@pytest.mark.parametrize("data", [UpdateCB(action=fleet.OPEN, tag="v5.0.1").pack(), "upd:install"])
async def test_the_main_button_opens_the_screen_in_place(sockdir, data):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM)) as h:
        await h.press(data)
        assert LISTED in h.shown and h.modules[ROOT].calls_of("check") == []
        assert not any(m.__api_method__ == "sendRichMessage" for m in h.s.tg.sent)


async def test_a_notification_brings_the_release_anew_and_loses_its_buttons(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM)) as h:
        await h.press(UpdateCB(action=fleet.OPEN, tag="v5.0.1"), mid=MID + 1)
        sent = h.s.tg.sent
        assert any(m.__api_method__ == "editMessageReplyMarkup" and m.message_id == MID + 1 for m in sent)
        new = [m for m in sent if m.__api_method__ == "sendRichMessage"]
        assert new and _begin("v5.0.1") in _card.body(new[-1]) and words.NOTIFY not in _card.body(new[-1])


@pytest.mark.parametrize("how", ["link", "door"])
async def test_a_link_and_a_door_open_from_memory(sockdir, how):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM)) as h:
        if how == "link":
            await h.say("/start upd")
        else:
            await h.press("go:upd")
        assert words.available("v5.0.1") in h.shown and h.modules[ROOT].calls_of("check") == []
        assert f"<details><summary>{LISTED}" in h.shown and words.NOTIFY in h.shown


# ── доступный выпуск ─────────────────────────────────────────────────────────
LISTED = "v5.0.1 — список изменений"


def _begin(tag: str) -> str:
    return UpdateCB(action=fleet.BEGIN, tag=tag).pack()


@pytest.mark.parametrize("how", ["link", "door", "word"])
async def test_the_version_of_the_main_opens_the_changelog_with_two_buttons_and_no_settings(sockdir, how):
    """С главной до обновления — версия и «⬆️ Обновить»; настроек раздела на экране нет."""
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM)) as h:
        if how == "link":
            await h.say("/start changes")
        else:
            await h.press("go:changes" if how == "door" else UpdateCB(action=fleet.OPEN, tag="v5.0.1"))
        assert f"<details open><summary>{LISTED}</summary><p>DUMMY changes</p></details>" in h.shown
        assert h.shown.endswith(fleet.release(words.INSTALL, "v5.0.1")) and _begin("v5.0.1") in h.shown and Menu(action="main").pack() in h.shown
        assert words.NOTIFY not in h.shown and words.SCHEDULE not in h.shown and h.modules[ROOT].calls_of("check") == []


async def test_a_release_that_cannot_be_installed_now_says_why_instead_of_the_button(sockdir):
    plan = replace(AIM, blocked=Blocked(why="migration_generation", tag="v5.0.1", generation=2, release_generation=3))
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=plan)) as h:
        await h.press("go:changes")
        assert words.blocked("v5.0.1") in h.shown and LISTED in h.shown
        assert _begin("v5.0.1") not in h.shown and Menu(action="main").pack() in h.shown


@pytest.mark.parametrize("given", [{}, {"state": FOUND, "plan": LEVEL_FIRST}, {"state": FOUND, "plan": AIM, "the_run": run("running")}],
                         ids=["gone", "levelling", "running"])
async def test_with_nothing_to_offer_the_section_opens(sockdir, given):
    """Обновились, ход идёт, сначала отставшие шлюзы — сказано в разделе; кнопки этого экрана там нет."""
    async with stand(sockdir, served=SERVED, answers=answers(**given)) as h:
        await h.press("go:changes")
        assert words.NOTIFY in h.shown and "<details open>" not in h.shown

