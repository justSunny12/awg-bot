"""Живое сообщение хода обновления парка: вид по прочитанному ходу, его итоги и предел длины.

Строка хода приходит доставкой (`live.deliver`) и рисуется по чтениям от имени человека чата: ход, шлюзы набора, план и
слоты одной пачкой, каналы — только когда есть шлюз не на связи, репозиторий выпусков — только у итога `done`. Строка,
отставшая от хода (ход уже другой), и закрывающая строка при ходе, который ещё идёт, — шаблоном строки. Отказ
чтения — шаблоном, отказ `denied` — чату ничего.

Цена ошибки: в сообщение одного хода ложится чужой; закрытое сообщение навсегда остаётся «обновляется»; итог называет
обновлённым сервер, который этим ходом не трогали, или молчит о шлюзе, оставшемся на новой версии; у большого парка
правка не влезает в предел Telegram, и в чате застывает прежний шаг; после перезапуска ход пишет второе сообщение.
"""
from __future__ import annotations

import dataclasses
import html
import re

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Channel, Slot
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Expect, Reason, Wait
from awgbot.bot import live
from awgbot.bot.events.compose import Note
from awgbot.bot.events.reads import Denied
from awgbot.bot.fleet import running
from awgbot.bot.place import Place
from awgbot.bot.tg import pace as tg_pace
from awgbot.proto import events as ev
from awgbot.render import hosts as words
from awgbot.render import links
from awgbot.render import running as page
from awgbot.render.fleet import why_words
from awgbot.render.textfmt import rich
from awgbot.render.updates import AGENT_JOURNAL, LOST, changelog_title
from tests5.bot._agent import until
from tests5.bot.events._kit import event
from tests5.bot.fleet.test_hosts import NEW, OLD, RUN, gw, plan, run, step
from tests5.bot.profiles._card import bodies
from tests5.bot.settings._stand import UID, stand

AT = "2026-12-26T12:00:00+00:00"
SEEN = "2026-12-25T09:30:00+00:00"
SERVED = {"updates": (updates_api.Api, ("run", "gateways", "plan")), "slots": (slots_api.Api, ("list", "channel"))}


def slot(n: int, name: str = "", label: str = "") -> Slot:
    return Slot(id=n, device=10 + n, name=name or f"gw{n}", label=label, link=f"awg-link-{n}", lan_mode=False,  # type: ignore[arg-type]
                lan_subnets=[], replacing=False, usable=True, created_at=AT)


def channel(n: int, online: bool = False) -> Channel:
    return Channel(slot=n, online=online, link_fresh=None, since=None, seen_at=SEEN, ever=True, has_snap=False,  # type: ignore[arg-type]
                   snapshot_at=None, version=OLD, awg_generation=None, outdated=False, other=None, clock_skew=None,
                   egress_ok=None, lan_addr=None, srv_ep=None, fault=None)


def gate(n: int) -> str:
    """Данные двери в карточку шлюза `n`."""
    return rich.GO + links.param(links.GW, n)


@pytest.fixture
def world():
    """Что отвечает агент: два шлюза (2 несёт трафик), ход по умолчанию — идёт, шагов нет."""
    return {"run": run(), "gws": [gw(slot=1), dataclasses.replace(gw(slot=2), active=True)],
            "plan": plan(), "slots": [slot(2, "Вега", "дача"), slot(1, "Орион")]}


def _wire(h, w) -> None:
    upd, slots = h.modules["updates"], h.modules["slots"]
    upd.answer_with("run", lambda: w["run"])
    upd.answer_with("gateways", lambda: w["gws"])
    upd.answer_with("plan", lambda target: w["plan"])
    slots.reset("list").answer_with("list", lambda: w["slots"])        # умолчание стенда — два своих шлюза
    slots.answer_with("channel", lambda slot: channel(int(slot)))


async def _deliver(h, variant: str, *, rid: str = RUN, markup=None, end: bool | None = None):
    one = event(ev.evt_softwareUpdate_fleet_progress, variant, fields={"run": rid, "tag": NEW.lstrip("v")})
    one = dataclasses.replace(one, at=AT, live=running.key(rid),
                              live_end=variant in running.ENDED if end is None else end)
    note = Note(f"tpl-{variant}", markup, True)
    return await live.deliver(h.s.link, h.s.bot, h.s.db, Place(UID), one, note, pace=tg_pace.of(h.s.bot))


def _rows(shown: str) -> list[str]:
    return re.findall(r"<tr><td>(.*?)</td>", shown)


async def test_the_run_lists_gateways_in_its_order_and_the_server_last(sockdir, world):
    """Сделавший шаг — первым, затем резервный, несущий трафик — последним среди шлюзов, сервер AWG — в конце; строка
    каждого — словами его состояния; все на связи — каналы не читаются; чтения — от имени человека чата."""
    world["run"] = run(steps=(1,))
    world["gws"] = [gw(step("done"), slot=1, version=NEW), dataclasses.replace(gw(slot=2), active=True),
                    gw(slot=3)]
    world["slots"] = [slot(2, "Вега", "дача"), slot(3, "Лира"), slot(1, "Орион")]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "step")
        shown = bodies(h.s)[-1]
        order = [n for r in _rows(shown) for n, name in ((1, "Орион"), (2, "Вега"), (3, "Лира")) if name in r] + \
            [0 for r in _rows(shown) if r == words.SERVER]
        assert order == [1, 3, 2, 0]
        assert rich.GO not in shown, "пока ход идёт, имена — без ссылок"
        assert words.SUCCESS in shown and shown.count(NEW) == 1, "выпуск назван один раз — заголовком"
        assert f"{words.UPDATING}" not in shown and words.QUEUE in shown and "tpl-" not in shown
        assert html.escape("дача") in shown
        assert h.modules["slots"].calls_of("channel") == []
        assert all(actor == f"telegram:{UID}" for op, actor in h.s.agent.actors if op.startswith("updates."))


async def test_a_gateway_off_line_says_when_it_was_seen_and_only_it_is_read(sockdir, world):
    world["gws"] = [gw(slot=1), dataclasses.replace(gw(slot=2, online=False), active=True)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "step")
        shown = bodies(h.s)[-1]
        assert "25.12" in shown and "09:30" in shown
        assert [dict(c) for c in h.modules["slots"].calls_of("channel")] == [{"slot": 2}]


async def test_a_silent_channel_read_still_draws_the_run(sockdir, world):
    world["gws"] = [gw(slot=1, online=False), gw(slot=2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        h.modules["slots"].reset("channel").refuse("channel", "unavailable", {})
        await _deliver(h, "step")
        shown = bodies(h.s)[-1]
        assert "tpl-" not in shown and words.gateway("away", seen="") in shown


@pytest.mark.parametrize("rid, end, state", [
    ("other", False, "running"),          # ход уже другой: строка отстала
    (RUN, True, "running"),               # закрывающая строка, а ход ещё идёт
    (RUN, True, "rolling_back"),
])
async def test_a_line_behind_the_run_or_an_end_before_it_goes_as_its_template(sockdir, world, rid, end, state):
    world["run"] = run(state)
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "done" if end else "step", rid=rid, end=end)
        assert bodies(h.s)[-1] == ("tpl-done" if end else "tpl-step")


async def test_the_state_comes_from_the_read_run_not_the_variant(sockdir, world):
    """Строка шага, прочитанная, когда ход уже кончился, рисует итог; кнопок у строки хода нет."""
    world["run"] = run("done", steps=(1, None))
    world["plan"] = plan(NEW)
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "step")
        shown = bodies(h.s)[-1]
        assert shown == page.done(NEW, True, [page.door(1, "Орион")], "", "")
        assert h.settings.calls_of("get") == [], "репозиторий читает только итог `done`"
        sent = h.s.tg.sent[-1]
        assert getattr(sent, "reply_markup", None) is None


@pytest.mark.parametrize("main, steps, failed, who", [
    (True, (1, None), None, words.who(True, 1)[0]),
    (False, (1,), 2, words.who(False, 2)[0]),
    (False, (), 1, words.who(False, 1)[0]),
])
async def test_rolling_back_names_whom_it_returns(sockdir, world, main, steps, failed, who):
    world["run"] = run("rolling_back", steps, failed_slot=failed, failed_main=main and None not in steps)
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rolling_back")
        head = re.search(r"<p>(.*?)</p>", bodies(h.s)[-1])
        assert head is not None and f"возвращаю {who} на" in head[1]


async def test_done_names_only_those_it_updated(sockdir, world):
    """Сервер уже стоял на выпуске — его в итоге нет, как и шлюза, который уже стоял; список
    изменений — раскрываемым блоком со ссылкой на выпуск в репозитории из настроек, обрезанный под предел."""
    world["run"] = run("done", steps=(1,))
    world["gws"] = [gw(step("done"), slot=1, version=NEW), gw(slot=2, version=NEW)]
    world["plan"] = dataclasses.replace(plan(NEW), body="\n".join(f"- правка {n}" for n in range(900)))
    async with stand(sockdir, served=SERVED, **{"updates.repo": "example/fork"}) as h:
        _wire(h, world)
        await _deliver(h, "done", markup=MENU)
        shown = bodies(h.s)[-1]
        head = re.search(r"<p>(.*?)</p>", shown)
        assert head is not None and gate(1) in head[1] and "сервер AWG" not in head[1]
        assert gate(2) not in shown
        assert changelog_title(NEW) in shown and "github.com/example/fork/releases/tag/" in shown
        assert page.seen(shown) <= page.BUDGET
        assert [dict(c) for c in h.settings.calls_of("get")] == [{"keys": ["updates.repo"]}]
        assert h.s.tg.sent[-1].reply_markup == MENU, "кнопки итога — таблицы действий строки"


async def test_done_without_the_run_target_changes_shows_no_list(sockdir, world):
    world["run"] = run("done", steps=(None,))
    world["plan"] = dataclasses.replace(plan(NEW), tag="v5.0.2", body="- чужой выпуск")
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "done")
        assert changelog_title(NEW) not in bodies(h.s)[-1]


async def test_rolled_back_shows_the_table_and_keeps_the_buttons(sockdir, world):
    reason = Reason(why="gateway", code="", detail="E: <dpkg> failed")
    world["run"] = run("rolled_back", (1,), undo=0, failed_slot=2, restored=True)
    world["gws"] = [gw(step("reverted"), slot=1), gw(step("failed", error=reason), slot=2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        sent = await _deliver(h, "rolled_back", markup=None)
        shown = bodies(h.s)[-1]
        assert words.who(False, 2)[0] in shown and words.returned(True) in shown
        assert "&lt;dpkg&gt;" in shown and "<dpkg>" not in shown
        assert shown.index("&lt;dpkg&gt;") < shown.index(LOST), "о потере — не после причины"
        assert not isinstance(sent, Denied) and sent.done


async def test_a_gateway_out_of_touch_has_not_returned_and_the_cause_is_said(sockdir, world):
    """Ход отменён из-за пропавшего шлюза: он ещё на новой версии, и ни одна строка хоста причины не называет."""
    lost = Reason(why="gw_lost")
    world["run"] = run("rolled_back", (1,), undo=0, failed_slot=2, restored=True, reason=lost)
    world["gws"] = [gw(step("reverted"), slot=1), gw(step("accepted"), slot=2, online=False)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rolled_back")
        shown = bodies(h.s)[-1]
        head = shown[:shown.index(why_words(lost.why)) + 1]
        assert f"{words.who(False, 1)[0]} {words.returned(False)}" in head, "вернулся один шлюз, а сказано о нескольких"


async def test_a_cause_said_in_the_line_of_a_host_is_not_repeated(sockdir, world):
    reason = Reason(why="gateway", code="digest")
    world["run"] = run("rolled_back", (1,), undo=0, failed_slot=2, restored=True, reason=reason)
    world["gws"] = [gw(step("reverted"), slot=1), gw(step("failed", error=reason), slot=2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rolled_back")
        assert bodies(h.s)[-1].count(why_words(reason.why, reason.code)) == 1


@pytest.mark.parametrize("failed, lost", [
    (step("failed", error=Reason(why="gateway", code="fetch")), False),      # архив не скачался: прежней версии не покидал
    (step("rolled_back", error=Reason(why="gateway", code="health")), True)])
async def test_a_failed_return_speaks_of_a_loss_only_when_someone_came_back(sockdir, world, failed, lost):
    world["run"] = run("rollback_failed", (1,), undo=0, failed_slot=2, revert_failed=[1], restored=True)
    world["gws"] = [gw(step("revert_failed", error=Reason(why="gw_revert_no_answer")), slot=1, version=NEW),
                    gw(failed, slot=2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rollback_failed")
        assert (LOST in bodies(h.s)[-1]) is lost


async def test_a_run_refused_before_any_installation_does_not_speak_of_a_loss(sockdir, world):
    world["run"] = run("rolled_back", (), undo=0, failed_slot=2)
    world["gws"] = [gw(slot=1), gw(step("refused", error=Reason(why="gateway", code="digest")), slot=2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rolled_back")
        assert LOST not in bodies(h.s)[-1]


async def test_rollback_failed_says_who_stayed_why_who_returned_and_who_missed_it(sockdir, world):
    """Шлюз — с причиной своей записи; шлюз, вернувшийся поздним ответом, в оставшихся не назван; пропустивший откат без
    связи — отдельной строкой; вернулся шлюз — «кто вернулся»; команда журнала."""
    gw_why = Reason(why="gw_revert_no_answer", detail="unit <failed>")
    world["run"] = run("rollback_failed", (1, 2, 3), undo=0, revert_failed=[1, 2], restored=True)
    world["gws"] = [gw(step("revert_failed", error=gw_why), slot=1, version=NEW), gw(step("reverted"), slot=2),
                    gw(step("done", hold=True), slot=3, version=NEW, online=False), gw(step("reverted"), slot=4)]
    world["slots"] = [slot(n) for n in (1, 2, 3, 4)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rollback_failed")
        shown = bodies(h.s)[-1]
        assert "unit &lt;failed&gt;" in shown and AGENT_JOURNAL in shown and LOST in shown
        lines = re.findall(r"(?:<p>|<br>)(.*?)(?=<br>|</p>)", shown)
        assert sum(gate(1) in x for x in lines) == 1 and sum(gate(3) in x for x in lines) == 1
        assert not any(gate(2) in x for x in lines), "вернувшийся поздним ответом — не в оставшихся"
        assert any(x.startswith("Шлюз — ") for x in lines), "вернулся один шлюз: 2"


@pytest.mark.parametrize("count", [1, 2])
async def test_the_server_that_did_not_return_is_named_and_the_gateways_are_said_to_stay_with_it(sockdir, world, count):
    """Причина и текст системы — сервера; ни «вернулся», ни «пропустил откат» о шлюзах не сказано."""
    main = Reason(why="server_not_back", detail="unit <failed>")
    ids = tuple(range(1, count + 1))
    world["run"] = run("rollback_failed", (*ids, None), undo=0, revert_failed_main=True, reason_main=main,
                       restored=True)
    world["gws"] = [gw(step("done", hold=True), slot=n, version=NEW, online=n == 1) for n in (1, 2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rollback_failed")
        stay = page.Stay("", OLD, why_words(main.why), str(main.detail))
        assert bodies(h.s)[-1] == page.failed_back([stay], "", "", [], NEW, with_server=count)


@pytest.mark.parametrize("why, said", [("server_silent", True), ("server_step_late", False)])
async def test_a_failed_return_begun_by_the_guard_says_what_it_began_with(sockdir, world, why, said):
    """Отдельного сообщения сторожа внутри хода нет, а строк хостов в этом итоге нет: причина — здесь."""
    world["run"] = run("rollback_failed", (1,), undo=0, failed_main=True, reason=Reason(why=why), revert_failed=[1], restored=True)
    world["gws"] = [gw(step("revert_failed", error=Reason(why="gw_revert_no_answer")), slot=1, version=NEW), gw(slot=2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rollback_failed")
        shown = bodies(h.s)[-1]
        assert (page.BEGAN + why_words(why) in shown) is said and (LOST in shown) is said


async def test_rollback_failed_with_nobody_back_has_no_such_part(sockdir, world):
    world["run"] = run("rollback_failed", (None,), undo=0, revert_failed_main=True, reason_main=None)
    world["gws"] = [gw(slot=1), gw(slot=2)]
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "rollback_failed")
        shown = bodies(h.s)[-1]
        assert " — " + html.escape("v5.0.0") + ". " not in shown and "Пока не нажмёшь" in shown


LONG = "<" * 64
MENU = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="menu", callback_data="probe")]])


@pytest.mark.parametrize("state", ["running", "rolled_back", "rollback_failed", "done"])
async def test_fifteen_gateways_with_long_names_and_reasons_fit_the_message(sockdir, world, state):
    why = Reason(why="gateway", code="x" * 32, detail="E" * 1000)
    ids = list(range(1, 16))
    stepped = state != "running"
    world["run"] = run(state, tuple(ids) if stepped else (), undo=0, revert_failed=ids if state == "rollback_failed" else [],
                       failed_slot=None, restored=stepped)
    gws = {"running": lambda n: gw(step("failed", error=why), slot=n),
           "rolled_back": lambda n: gw(step("failed", error=why), slot=n),
           "rollback_failed": lambda n: gw(step("revert_failed", error=why), slot=n, version=NEW),
           "done": lambda n: gw(step("done"), slot=n, version=NEW) if n % 2 else gw(slot=n, online=False)}
    world["gws"] = [gws[state](n) for n in ids]
    world["slots"] = [slot(n, LONG, "<" * 32) for n in ids]
    world["plan"] = dataclasses.replace(plan(NEW), body="- " + "y" * 3000)
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, {"running": "step"}.get(state, state))
        shown = bodies(h.s)[-1]
        assert "tpl-" not in shown and page.seen(shown) <= page.BUDGET
        rows = shown.count(html.escape(LONG)) if state == "running" else sum(gate(n) in shown for n in ids)
        assert rows == len(ids) or page.more(1)[:6] in shown, "не вошедшие — числом"


async def test_the_server_waits_in_words_of_the_plan(sockdir, world):
    world["plan"] = dataclasses.replace(plan(), wait=Wait(why="reconnect"), expect=Expect(slots=[2], until=AT))
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        await _deliver(h, "step")
        assert words.wait_back(["Вега"]) in bodies(h.s)[-1]


@pytest.mark.parametrize("refusal, want", [("denied", None), ("unavailable", "tpl-step")])
async def test_a_refused_read_hides_the_line_or_falls_back_to_its_template(sockdir, world, refusal, want):
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        h.modules["updates"].reset("run").refuse("run", refusal, {})
        before = len(bodies(h.s))
        got = await _deliver(h, "step")
        if want is None:
            assert isinstance(got, Denied) and len(bodies(h.s)) == before
        else:
            assert bodies(h.s)[-1] == want


async def test_after_a_restart_of_the_bot_and_the_server_the_same_message_is_edited(sockdir, world):
    """Память процесса бота — новая, агент перезапущен: следующая строка хода правит то же сообщение по записи базы."""
    async with stand(sockdir, served=SERVED) as h:
        _wire(h, world)
        first = await _deliver(h, "started")
        assert not isinstance(first, Denied) and first.message is not None
        live._mem.clear()
        old = h.s.link.held()
        await h.s.agent.stop()
        await h.s.agent.start()
        await until(lambda: h.s.link.held() not in (None, old))
        world["run"] = run(steps=(1,))
        world["gws"] = [gw(step("sent"), slot=1), dataclasses.replace(gw(slot=2), active=True)]
        await _deliver(h, "step")
        last = h.s.tg.sent[-1]
        assert last.__api_method__ == "editMessageText" and last.message_id == first.message
        assert words.UPDATING in bodies(h.s)[-1]


def test_the_builder_is_registered_for_its_key():
    assert live.kind_of(running.key(RUN)) == running.PREFIX and live._builders[running.PREFIX] is running.build


def _host(n: int, value: int, detail: int) -> page.Host:
    return page.Host(page.gw_label(n, LONG), "v" * value, "E" * detail)


def test_texts_of_the_system_go_first_and_then_the_hosts_over_the_limit_go_by_number():
    """Не влезает только с текстами системы — уходят они, хосты все; не влезают и хосты — не вошедшие числом."""
    roomy = page.going(NEW, [_host(n, 100, 1000) for n in range(1, 16)])
    assert page.seen(roomy) <= page.BUDGET and "<code>" not in roomy and all(gate(n) in roomy for n in range(1, 16))
    full = page.going(NEW, [_host(n, 120, 0) for n in range(1, 3)] + [_host(3, 120, 100)])
    assert "<code>" in full, "влезает — тексты системы на месте"
    tight = page.going(NEW, [_host(n, 400, 0) for n in range(1, 16)])
    assert page.seen(tight) <= page.BUDGET and not all(gate(n) in tight for n in range(1, 16))
    left = sum(gate(n) not in tight for n in range(1, 16))
    assert page.more(left) in html.unescape(tight)
