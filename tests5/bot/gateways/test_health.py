"""«🩺 Здоровье» шлюза и «🚑 Восстановить» над подставным агентом: показания читаются у агента того шлюза, чей экран;
нажатие — живой замер с «Проверяю…» сразу, возврат без нажатия — последний такт; 🔴 и 🟡 — по проверкам, выключенное и
прошедшее не выводится; величины нет — строки нет; замер не уложился в срок — «не ответили», а не «проблем нет»; связи
нет — одна строка без «Восстановить»; шлюз другой линии выпусков не читается. Вопрос называет перерыв РФ-доступа только
у несущего трафик; «да» исполняется один раз, исход — по ответу целиком, поздний — подсветкой; занятая обвязка — словами;
оборванная связь — исход неизвестен.

Цена ошибки: показания чужого шлюза; замер, который не дождались, выглядит «проблем нет»; SMART без вердикта назван «в
порядке»; кнопка «Восстановить» при отсутствии связи шлёт приказ в пустоту; «восстановлен», когда перезапуск обвязки ещё
идёт; второе «да» переподнимает линк ещё раз; оборванная связь сказана «не восстановлен».
"""
from __future__ import annotations

import asyncio
import dataclasses
import threading
import typing
from datetime import datetime, timezone

import pytest

from awgbot.agent.gw.host.model import UNSURE, Reasserted
from awgbot.agent.gw.model import Check, CheckCode, Note, NoteCode
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.mon.model import Hardware, Health, Module, Power, ThrottleCode
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Load, Resources
from awgbot.agent.slots.model import NO_SLOT
from awgbot.bot import errors
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.handlers.admin.gateways import health as screen
from awgbot.bot.keyboards.gateways import health as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render import chat
from awgbot.render.gateways import checks
from awgbot.render.gateways import health as words
from awgbot.render.clock import Clock
from awgbot.render.gateways import terms
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import until
from tests5.bot.gateways import _stand
from tests5.bot.gateways._stand import AT, ORION, VEGA, relayed, stand
from tests5.bot.profiles import _card

MIB, GIB = 1024 ** 2, 1024 ** 3
HOST = "vega-gw"
RES = Resources(cpu=Load(12, 1200), ram=Load(40, 4000), disk=Load(23, 2300), disk_avail=88 * GIB, ram_total=3975 * MIB,
                ram_available=2345 * MIB, disks=[], uptime=100, hostname=HOST, at=AT, fresh=True)
HW = Hardware(hostname=HOST, temp_mc=48_000, power=Power(now=(), ever=()), smart="ok", kernels_total=2, kernels_missing=(),
              module=Module("1.0.20240711", "ABC", ""), at=AT, fresh=True)
FINE = Health(fresh=True, checks=(Check("link", True), Check("ssh_port", None, "ssh", off=True)), egress_ok=True, problems=0,
              at=AT)
SICK = Health(fresh=True, checks=(
    Check("egress", False, note=Note("silent", names=("<b>8.8.8.8</b>",))),
    Check("chains", False, note=Note("missing", names=("awg_fwd",))),
    Check("client_masq", False, heal=True, note=Note("other_iface", names=("eth1",))),
    Check("lan_dns", None, "lan", note=Note("first_tick")),
    Check("ip_forward", False, off=True, note=Note("off")),
    Check("link", True)), egress_ok=False, problems=2, at=AT)
SERVED = {"health": (health_api.Api, ("resources",)), "gw.mon": (mon_api.Api, ("state", "hardware", "repair", "refresh"))}
ANSWERS = {"health": {"resources": RES}, "gw.mon": {"state": FINE, "hardware": HW, "repair": Reasserted("done"), "refresh": FINE}}
OFFLINE = {"via": "gateway", "why": "offline"}
OPEN = kb.at(kb.HEALTH, VEGA.id)
ASK = kb.at(kb.REPAIR, VEGA.id, kb.HEALTH)
YES = kb.at(keys.REPAIR_YES, VEGA.id, kb.HEALTH).pack()
CANCEL = CancelCB(kind=kb.HEALTH_KIND, ref=VEGA.id).pack()
STALE = (chat.STALE_MENU, False)
CLOCK = Clock(tz=timezone.utc, now=datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc))


def _on(sockdir, **answers):
    said = {name: {**ANSWERS[name], **answers.get(name, {})} for name in ANSWERS}
    return stand(sockdir, served=SERVED, answers=said)


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _mon(h):
    return h.modules["gw.mon"]


def _slow(answer: object) -> tuple[threading.Event, threading.Event, object]:
    """Ответ, который ждёт отмашки теста: `entered` — вызов пришёл, `release` — отпустить."""
    entered, release = threading.Event(), threading.Event()

    def run(**_):
        entered.set()
        assert release.wait(10)
        return answer
    return entered, release, run


async def test_the_press_says_checking_at_once_and_reads_that_gateway_live(sockdir):
    async with _on(sockdir) as h:
        await h.press(OPEN)
        assert h.answers[0] == (Toast.checking, False)
        assert sorted(relayed(h)) == [("gw.mon.hardware", 2), ("gw.mon.state", 2), ("health.resources", 2)]
        assert [dict(c) for c in _mon(h).calls_of("state")] == [{"live": True}]
        shown = h.shown
        assert words.head(HOST) in shown and words.NONE in shown and VEGA.name in shown and ORION.name not in shown
        assert words.ram_free(2345 * MIB) in shown and words.disk_free(88 * GIB) in shown and words.SMART_OK in shown
        assert words.POWER_OK in shown and words.module(HW.module.version, 2) in shown
        assert ASK.pack() not in _datas(h) and OPEN.pack() in _datas(h), "проблем нет — восстанавливать нечего, 🔄 есть"


async def test_red_and_yellow_rows_come_from_the_checks_and_the_rest_is_not_shown(sockdir):
    async with _on(sockdir, **{"gw.mon": {"state": SICK}}) as h:
        await h.press(OPEN)
        shown = h.shown
        assert words.problems(2) in shown and words.NONE not in shown
        assert f"🔴 {checks.name('egress')}" in shown and f"🔴 {checks.name('chains')}" in shown
        assert f"🟡 {checks.name('client_masq')}" in shown and f"🟡 {checks.name('lan_dns')}" in shown
        assert checks.name("ip_forward") not in shown and f" {checks.name('link')}<" not in shown
        assert "&lt;b&gt;8.8.8.8&lt;/b&gt;" in shown and "<b>8.8.8.8</b>" not in shown, "имя с хоста экранировано"
        assert ASK.pack() in _datas(h)


async def test_a_smart_failure_counts_and_says_to_replace_the_disk(sockdir):
    async with _on(sockdir, **{"gw.mon": {"hardware": dataclasses.replace(HW, smart="fail")}}) as h:
        await h.press(OPEN)
        shown = h.shown
        assert words.problems(1) in shown and words.SMART_FAIL in shown and words.REPLACE_DISK in shown
        assert ASK.pack() not in _datas(h), "носитель «Восстановить» не чинит"


@pytest.mark.parametrize("power,said,advice", [
    (Power(now=("under_voltage",), ever=("under_voltage",)), words.power_bad(("under_voltage",)), True),
    (Power(now=(), ever=("throttled", "freq_capped")), words.power_was(("throttled", "freq_capped")), False),
], ids=["now", "ever"])
async def test_the_power_row_says_now_and_since_boot(sockdir, power, said, advice):
    async with _on(sockdir, **{"gw.mon": {"hardware": dataclasses.replace(HW, power=power)}}) as h:
        await h.press(OPEN)
        assert said in h.shown and (words.CHECK_POWER in h.shown) is advice


async def test_a_value_that_is_not_known_has_no_row_and_is_not_called_fine(sockdir):
    blind = dataclasses.replace(HW, temp_mc=None, power=None, smart=None, kernels_total=None, module=Module("", "", ""),
                                fresh=False)
    async with _on(sockdir, health={"resources": dataclasses.replace(RES, ram_available=None)},
                   **{"gw.mon": {"hardware": blind}}) as h:
        await h.press(OPEN)
        shown = h.shown
        assert f">{words.RAM}<" not in shown and f">{words.POWER}<" not in shown and f">{words.MODULE}<" not in shown
        assert words.SMART_OK not in shown and words.POWER_OK not in shown and words.NOT_MEASURED in shown
        assert words.disk_free(88 * GIB) in shown and words.head(HOST) in shown


async def test_one_kernel_does_not_say_built_for_all(sockdir):
    async with _on(sockdir, **{"gw.mon": {"hardware": dataclasses.replace(HW, kernels_total=1)}}) as h:
        await h.press(OPEN)
        assert words.module(HW.module.version, None) in h.shown and words.module(HW.module.version, 1) not in h.shown


async def test_no_link_is_one_line_without_repair(sockdir):
    async with _on(sockdir) as h:
        for op in ("state", "hardware"):
            _mon(h).reset(op).refuse(op, "unavailable", OFFLINE)
        h.modules["health"].reset("resources").refuse("resources", "unavailable", OFFLINE)
        await h.press(OPEN)
        assert terms.NO_LINK in h.shown and ASK.pack() not in _datas(h) and words.NONE not in h.shown
        assert chat.INTERNAL not in h.shown and h.answers[0] == (Toast.checking, False)


async def test_a_live_check_past_its_limit_is_unknown_not_fine(sockdir, monkeypatch):
    monkeypatch.setattr(screen, "LIVE_S", 0.3)
    entered, release, slow = _slow(FINE)
    async with _on(sockdir) as h:
        _mon(h).reset("state").answer_with("state", slow)
        try:
            await h.press(OPEN)
        finally:
            release.set()
        assert entered.is_set() and words.UNANSWERED in h.shown and words.NONE not in h.shown
        assert words.ram_free(2345 * MIB) in h.shown and ASK.pack() not in _datas(h)


async def test_a_gateway_of_another_release_line_is_not_read(sockdir):
    old = dataclasses.replace(VEGA, usable=False)
    async with stand(sockdir, served=SERVED, answers={**ANSWERS, "slots": {"list": [ORION, old]}}) as h:
        await h.press(OPEN)
        assert relayed(h) == [] and chat.GATEWAY_LINE in h.shown and ASK.pack() not in _datas(h)


async def test_a_removed_gateway_opens_the_list(sockdir):
    async with _on(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(OPEN)
        assert relayed(h) == [] and Toast.no_slot in h.shown + "".join(a for a, _ in h.answers)


@pytest.mark.parametrize("slot,cut", [(ORION.id, True), (VEGA.id, False)], ids=["carries", "standby"])
async def test_the_question_names_the_break_only_for_the_carrying_gateway(sockdir, slot, cut):
    async with _on(sockdir, **{"gw.mon": {"state": SICK}}) as h:
        await h.press(kb.at(kb.HEALTH, slot))
        await h.press(kb.at(kb.REPAIR, slot, kb.HEALTH))
        name = (ORION if slot == ORION.id else VEGA).name
        assert words.ask(terms.name(slot, name, (ORION if slot == ORION.id else VEGA).label), cut)[1] in h.shown
        assert kb.at(keys.REPAIR_YES, slot, kb.HEALTH).pack() in _datas(h)
        assert CancelCB(kind=kb.HEALTH_KIND, ref=slot).pack() in _datas(h) and _mon(h).calls_of("repair") == []


async def test_coming_back_without_a_press_does_not_measure_live_again(sockdir):
    async with _on(sockdir, **{"gw.mon": {"state": SICK}}) as h:
        await h.press(OPEN)
        await h.press(ASK)
        await h.press(CANCEL)
        assert [dict(c)["live"] for c in _mon(h).calls_of("state")] == [True, False, False]
        assert words.problems(2) in h.shown and YES not in _datas(h)


async def test_a_double_yes_repairs_once_and_says_restored(sockdir):
    entered, release, slow = _slow(Reasserted("done"))
    async with _on(sockdir, **{"gw.mon": {"state": SICK}}) as h:
        _mon(h).reset("repair").answer_with("repair", slow)
        await h.press(OPEN)
        await h.press(ASK)
        first = asyncio.create_task(h.press(YES))
        await until(entered.is_set)
        await h.press(YES)
        release.set()
        await first
        assert len(_mon(h).calls_of("repair")) == 1 and relayed(h)[-1] != ("gw.mon.repair", 1)
        assert h.answers[-1] == (words.REPAIRED, False)


@pytest.mark.parametrize("got,said", [
    (Reasserted("timeout"), words.GOING),
    (Reasserted("timeout", why=UNSURE), words.UNSURE),
    (Reasserted("throttled"), words.not_repaired(words.EARLY)),
    (Reasserted("failed", why="unit", detail="Job failed: <exit 1>"), words.not_repaired("Job failed: <exit 1>")),
    (Reasserted("failed", why="unit"), words.not_repaired(words.FAILED)),
], ids=["going", "unsure", "early", "detail", "plain"])
async def test_an_outcome_that_is_not_done_is_not_called_restored(sockdir, got, said):
    async with _on(sockdir, **{"gw.mon": {"state": SICK, "repair": got}}) as h:
        await h.press(OPEN)
        await h.press(ASK)
        await h.press(YES)
        assert h.answers[-1] == (toast_cap(said), True) and (words.REPAIRED, False) not in h.answers


@pytest.mark.parametrize("why", ["applying", "activating", "retrying", "unit_unread"])
async def test_a_busy_gateway_is_said_in_words(sockdir, why):
    async with _on(sockdir, **{"gw.mon": {"state": SICK}}) as h:
        _mon(h).reset("repair").refuse("repair", "busy", {"why": why})
        await h.press(OPEN)
        await h.press(ASK)
        await h.press(YES)
        assert h.answers[-1] == (toast_cap(words.not_repaired(words.BUSY[why])), True)
        assert words.head(HOST) in h.shown and YES not in h.shown, "экран, с которого спросили, без вопроса"
        assert chat.INTERNAL not in "".join(a for a, _ in h.answers)


async def test_a_link_lost_mid_repair_is_unknown_not_failed(sockdir):
    async with _on(sockdir, **{"gw.mon": {"state": SICK}}) as h:
        _mon(h).reset("repair").refuse("repair", "unavailable", {"via": "gateway", "why": "closed"})
        await h.press(OPEN)
        await h.press(ASK)
        await h.press(YES)
        said = h.answers[-1][0]
        assert said == toast_cap(chat.TIMED_OUT) and "не восстановлен" not in said.lower()
        assert words.head(HOST) in h.shown and YES not in h.shown, "экран, с которого спросили, без вопроса"


async def test_a_repair_that_outlives_the_answer_marks_the_head_row(sockdir, monkeypatch):
    entered, release, slow = _slow(Reasserted("done"))
    async with _on(sockdir, **{"gw.mon": {"state": SICK}}) as h:
        _mon(h).reset("repair").answer_with("repair", slow)
        await h.press(OPEN)
        await h.press(ASK)

        async def ring(_seconds):
            await until(entered.is_set)
        monkeypatch.setattr(h.s.gate, "_wait", ring)
        pressed = asyncio.create_task(h.press(YES))
        await until(lambda: (chat.WORKING, False) in h.answers)
        release.set()
        await pressed
        assert h.shown.partition(words.head(HOST))[2].startswith('</td><td align="right"><mark>')


async def test_a_yes_without_its_question_is_stale(sockdir):
    async with _on(sockdir) as h:
        await h.press(YES)
        assert h.answers == [STALE] and _mon(h).calls_of("repair") == []


def test_every_code_of_the_contract_has_words():
    assert set(checks.CHECKS) == set(typing.get_args(CheckCode))
    assert set(words.NOTES) == set(typing.get_args(NoteCode))
    assert set(checks.THROTTLE) == set(typing.get_args(ThrottleCode))
    blank = [c for c in typing.get_args(NoteCode) if not words.note(Note(c, names=("x",), number=3, since=AT), CLOCK)]
    assert blank == ["unknown"], "незнакомое пояснение — без слов, прочие сказаны"


async def test_a_repaired_gateway_is_measured_anew_and_a_failed_repair_is_not(sockdir):
    """Рядом с «восстановлен» прежние 🔴 были бы неправдой: последний такт снят до восстановления."""
    async with _on(sockdir) as h:
        await h.press(ASK)
        await h.press(YES)
        assert len(_mon(h).calls_of("refresh")) == 1
        _mon(h).reset("repair").answer("repair", Reasserted("throttled"))
        await h.press(ASK)
        await h.press(YES)
        assert len(_mon(h).calls_of("refresh")) == 1


async def test_an_unknown_end_of_a_repair_closes_the_question(sockdir):
    """Восстановление могло и начаться: живое «да» перезапустило бы обвязку второй раз."""
    async with _on(sockdir) as h:
        _mon(h).reset("repair").refuse("repair", "unavailable", {"via": "gateway", "why": "timeout"})
        await h.press(ASK)
        await h.press(YES)
        assert h.answers[-1] == (errors.toast("timeout"), True)
        await h.press(YES)
        assert len(_mon(h).calls_of("repair")) == 1


async def test_a_late_measure_does_not_cover_the_screen_the_person_went_to(sockdir):
    """Замер идёт до полутора минут; человек ушёл и начал ввод — «Здоровье» не ложится поверх и ввода не закрывает."""
    async with _on(sockdir) as h:
        began, go, answer = _slow(FINE)
        _mon(h).reset("state").answer_with("state", answer)
        late = asyncio.create_task(h.press(OPEN))
        await until(began.is_set)
        ctx = h.dp.fsm.get_context(bot=h.s.bot, chat_id=_stand.UID, user_id=_stand.UID)
        await h.say("привет")                             # человек написал другое
        await ctx.set_state("probe:value")
        go.set()
        await late
        assert await h.waiting(), "поздний экран закрыл ввод"
        assert words.head(HOST) not in "".join(_card.bodies(h.s))
