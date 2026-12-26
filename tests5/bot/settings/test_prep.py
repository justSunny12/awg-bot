"""«🚚 Порт или подсеть»: введённые порт и подсеть живут черновиком на экране и уходят в подъём; форма и частный
диапазон подсети проверяются до агента; отказ подъёма — словами без текста системы; исход неизвестен — без «ничего
не изменилось»; второе касание подъёма не повторяет; кнопка уведомления — без черновика, сервер новым меню; переезд,
который уже не начать, — экран «Сервер AWG».

Цена ошибки: интерфейс поднят не на том порту, что ввёл администратор; второй интерфейс заведён дважды; человеку
показан путь файла хоста; «ничего не изменилось» при неизвестном исходе — и повтор вслепую.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import replace

import pytest

from awgbot.agent.migration.model import MigrationState, Prepared
from awgbot.bot.callbacks import SetCB
from awgbot.proto.types import Port
from awgbot.render import chat
from awgbot.render import migration as reasons
from awgbot.render.settings import move as words
from awgbot.render.settings import terms
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import until
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import MID, PUBLIC, stand

OPEN, PORT, SUBNET = SetCB(sec="mig_prep"), SetCB(sec="mig_prep", act="edit", key="port"), SetCB(
    sec="mig_prep", act="edit", key="subnet")
GO = SetCB(sec="mig_prep", act="do", key="go")
UP = Prepared(interface="awg1", port=Port(443), subnet_prefix="10.20.30")
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})


def _cap(said: str) -> str:
    """Причина отказа стоит в сообщении предложением."""
    return said[:1].upper() + said[1:]


def _notes(h) -> list[str]:
    """Тексты хода и итога подъёма: обычные сообщения, не меню."""
    return [m.text for m in h.s.tg.sent
            if m.__api_method__ in ("sendMessage", "editMessageText") and getattr(m, "text", None)]


def _prepared(h) -> list[tuple[object, object]]:
    return [(c["port"], c["subnet_prefix"]) for c in h.modules["migration"].calls_of("prepare")]


async def test_the_draft_keeps_both_values_and_goes_into_the_preparation(sockdir):
    async with stand(sockdir) as h:
        h.modules["migration"].answer("prepare", UP)
        await h.press(OPEN)
        assert words.RANDOM in h.shown and words.FREE in h.shown
        await h.press(PORT)
        await h.say("443")
        await h.press(SUBNET)
        await h.say("10.20.30")
        assert "443" in h.shown and "10.20.30.0/24" in h.shown and not await h.waiting()
        await h.press(GO)
        assert _prepared(h) == [(443, "10.20.30")]
        assert "awg1" in _notes(h)[-1] and "set:srv:edit:" in "".join(_card.datas(h.shown))


async def test_a_cancelled_input_keeps_what_was_entered_before(sockdir):
    async with stand(sockdir) as h:
        h.modules["migration"].answer("prepare", UP)
        await h.press(OPEN)
        await h.press(PORT)
        await h.say("443")
        await h.press(SUBNET)
        await h.press("x:set_mig_prep:0")
        assert "443" in h.shown and not await h.waiting()
        await h.press(GO)
        assert _prepared(h) == [(443, None)]


async def test_opening_the_screen_again_forgets_the_draft(sockdir):
    async with stand(sockdir) as h:
        h.modules["migration"].answer("prepare", UP)
        await h.press(OPEN)
        await h.press(PORT)
        await h.say("443")
        await h.press(OPEN)
        assert words.RANDOM in h.shown
        await h.press(GO)
        assert _prepared(h) == [(None, None)]


@pytest.mark.parametrize("said", ["abc", "0", "65536", "-1", "４４３"])
async def test_what_is_not_a_port_is_asked_again(sockdir, said):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.press(PORT)
        await h.say(said)
        assert words.BAD_PORT in h.shown and await h.waiting()


@pytest.mark.parametrize("said", ["10.20.30.0/24", "10.20.30.0", "10.20.30/24", "10.20.30", " 010.20.30 "])
async def test_a_subnet_may_go_without_its_mask_and_last_zero(sockdir, said):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.press(SUBNET)
        await h.say(said)
        assert "10.20.30.0/24" in h.shown and not await h.waiting()


@pytest.mark.parametrize("said,why", [
    ("10.20.30.5", words.BAD_SUBNET), ("10.20.30.0/16", words.BAD_SUBNET), ("10.20", words.BAD_SUBNET),
    ("10.20.300", words.BAD_SUBNET), ("a.b.c", words.BAD_SUBNET), ("", words.BAD_SUBNET),
    ("203.0.113", words.NOT_PRIVATE), ("172.32.0", words.NOT_PRIVATE), ("192.169.1.0/24", words.NOT_PRIVATE)])
async def test_a_subnet_of_the_wrong_form_or_not_private_is_asked_again(sockdir, said, why):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.press(SUBNET)
        await h.say(said or " ")
        assert why in h.shown and await h.waiting()


@pytest.mark.parametrize("said", ["172.16.0", "172.31.255", "192.168.77"])
async def test_the_edges_of_the_private_ranges_are_taken(sockdir, said):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.press(SUBNET)
        await h.say(said)
        assert f"{said}.0/24" in h.shown and not await h.waiting()


@pytest.mark.parametrize("refusal,said", [
    (("busy", {"why": "preparing"}), _cap(reasons.blocked("preparing"))),
    (("busy", {"why": "restart"}), _cap(reasons.blocked("restart"))),
    (("failed", {"why": "blocked", "blocked": "prepared"}), _cap(reasons.blocked("prepared"))),
    (("failed", {"why": "blocked", "blocked": "generation", "generation": 3}), _cap(reasons.blocked("generation", 3))),
    (("failed", {"why": "port"}), _cap(words.port_taken(443))),
    (("failed", {"why": "no_name"}), _cap(reasons.why("no_name"))),
    (("failed", {"why": "subnet", "subnet": "private"}), reasons.subnet_refused({"subnet": "private"})),
    (("failed", {"why": "subnet", "subnet": "taken", "by": "iface", "name": "<awg9>", "slot": None}), "&lt;awg9&gt;"),
    (("failed", {"why": "subnet"}), reasons.subnet_refused({})),
    (("failed", {"why": "script", "host": {"op": "x", "code": "failed", "why": "", "detail": "/etc/amnezia: denied"}}),
     _cap(reasons.why("script"))),
    (("failed", {"why": "script", "ran": {"end": "exit", "why": "", "detail": "Traceback /usr/lib"}}),
     _cap(reasons.why("script"))),
    (("failed", {"why": "unavailable"}), _cap(reasons.why("unavailable"))),
    (HOST_DOWN, _cap(reasons.why("unavailable")))])
async def test_every_refusal_of_the_preparation_is_said_without_the_system_text(sockdir, refusal, said):
    async with stand(sockdir) as h:
        h.modules["migration"].refuse("prepare", *refusal)
        await h.press(OPEN)
        await h.press(PORT)
        await h.say("443")
        await h.press(GO)
        last = _notes(h)[-1]
        assert said in last and words.UNTOUCHED in last and words.FAILED in last
        assert "/etc" not in last and "/usr" not in last and "<awg9>" not in last


@pytest.mark.parametrize("refusal", [("timeout", {}), ("failed", {"why": "interrupted"})])
async def test_an_unknown_outcome_does_not_say_nothing_changed(sockdir, refusal):
    async with stand(sockdir) as h:
        h.modules["migration"].refuse("prepare", *refusal)
        await h.press(OPEN)
        await h.press(GO)
        assert words.UNTOUCHED not in _notes(h)[-1]


async def test_a_second_touch_does_not_prepare_twice(sockdir):
    gate = threading.Event()

    def slow(port, subnet_prefix):
        gate.wait(10)
        return UP
    async with stand(sockdir) as h:
        h.modules["migration"].answer_with("prepare", slow)
        await h.press(OPEN)
        first = asyncio.create_task(h.press(GO))
        try:
            await until(lambda: len(_prepared(h)) == 1)
            await h.press(GO)
            assert h.answers[-1] == (Toast.stale, True)
        finally:
            gate.set()
        await first
        await h.press(GO)                                  # опоздавшее касание после удачи — тоже устаревшее
        assert len(_prepared(h)) == 1 and h.answers[-1] == (Toast.stale, True)


async def test_the_notification_button_prepares_without_the_draft_and_loses_its_button(sockdir):
    async with stand(sockdir) as h:
        h.modules["migration"].answer("prepare", UP)
        await h.press(OPEN)
        await h.press(PORT)
        await h.say("443")
        h.s.tg.sent.clear()
        await h.press(GO, mid=MID + 1)
        assert _prepared(h) == [(None, None)]
        assert any(m.__api_method__ == "editMessageReplyMarkup" and m.message_id == MID + 1 for m in h.s.tg.sent)
        assert "awg1" in _notes(h)[-1] and "set:srv:edit:" in "".join(_card.datas(h.shown))


async def test_a_button_of_a_former_release_with_the_port_inside_is_stale(sockdir):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.press(SetCB(sec="mig_prep", act="do", key="go", val="51820"))
        assert _prepared(h) == [] and h.answers[-1][0] == chat.STALE_MENU      # ушла обработчику устаревших кнопок


@pytest.mark.parametrize("state", [MigrationState(stage="running", window="awg1"), MigrationState(stage="prepared"),
                                   MigrationState(stage="off", restart="awg1")])
async def test_a_move_that_cannot_start_opens_the_server_instead(sockdir, state):
    async with stand(sockdir) as h:
        h.modules["migration"].reset("state").answer("state", state)
        await h.press(OPEN)
        doors = "".join(_card.datas(h.shown))
        assert "set:srv:edit:" in doors and "set:mig_prep:" not in doors


async def test_a_silent_host_service_leaves_the_screen_open(sockdir):
    async with stand(sockdir) as h:
        h.modules["peers"].reset("ifaces_strict").refuse("ifaces_strict", *HOST_DOWN)
        await h.press(OPEN)
        assert terms.UNREAD in h.shown and "set:mig_prep:do:go:" in _card.datas(h.shown)


@pytest.mark.parametrize("decision,shown", [("pending", True), ("none", False)])
async def test_the_own_resolver_is_named_only_once_decided(sockdir, decision, shown):
    async with stand(sockdir) as h:
        h.modules["resolver"].reset("users").answer("users", replace(PUBLIC, decision=decision))
        await h.press(OPEN)
        assert (words.OWN_DNS in h.shown) == shown
        assert words.now(43125, "10.8.1.0/24") in h.shown and words.plan(3, 2) in h.shown


async def test_the_screen_reached_by_moving_now_or_after_a_cancel_still_takes_input(sockdir):
    """Экран открыт не своей кнопкой — «Переехать сейчас» и отмена ввода, — а ввод и подъём с него работают."""
    async with stand(sockdir) as h:
        h.modules["migration"].answer("prepare", UP)
        await h.press(SetCB(sec="dns", act="do", key="now"))
        await h.press(PORT)
        await h.press("x:set_mig_prep:0")
        await h.press(SUBNET)
        await h.say("10.20.30")
        await h.press(GO)
        assert _prepared(h) == [(None, "10.20.30")]
