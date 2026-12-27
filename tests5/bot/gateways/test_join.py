"""Выбор устройства для шлюза и вопросы перед командой над подставным агентом: режим по входу и числу шлюзов, отказы
входа окном (ещё один шлюз не завести, доступ не развёрнут, шлюз на другой линии, шлюз сняли), список страницами,
устройство, которое удалили или заняли, вопрос и его «да» — одна выдача с тем, что выбрано, перенос настроек SSH-доступа
у замены, открытая заявка слота строкой, устаревшие кнопки прежнего мастера и сменившегося вопроса.

Цена ошибки: выбор открывается там, где команда всё равно не выйдет; двойное «да» выпускает две команды и первая гаснет
у человека на глазах; кнопка прежнего вопроса выпускает команду не для того устройства; замена молча теряет или
переносит настройки SSH-доступа вопреки выбору; имя устройства от человека ломает разметку.
"""
from __future__ import annotations

import asyncio
import dataclasses
import threading

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import CanAdd, Candidate, Issued, Join, JoinPeek, Keep
from awgbot.bot import errors, screens
from awgbot.bot.callbacks import CancelCB, PageCB
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import join as keys
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.render import chat
from awgbot.render.gateways import join as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import until
from tests5.bot.gateways._stand import AT, ORION, stand
from tests5.bot.profiles import _card
from tests5.bot.profiles._card import body

CMD = "curl -fsSL https://example.org/i.sh | sudo bash -s -- --join AWGJ1.DUMMY"
NOTE_MID = 900
CANDS = [Candidate(id=21, name="iPhone <i>", address="192.0.2.2"), Candidate(id=22, name="MacBook", address="192.0.2.3")]
SERVED = {"slots": (slots_api.Api, ("candidates", "can_add", "keep", "join", "join_peek", "join_issue", "join_command"))}
ANSWERS = {"slots": {"candidates": CANDS, "can_add": CanAdd(ok=True, why="", max=2), "join": None,
                     "keep": Keep(slot=1, state="saved", at=AT), "join_peek": JoinPeek(slot=3, name="Шлюз 3"),
                     "join_command": CMD}}
STALE = (chat.STALE_MENU, False)                 # кнопку не разобрал ни один экран
SILENT = {"via": "core", "op": "link.up", "code": "failed", "why": "", "detail": ""}


def at(action: str, slot: int = 0, val: str = "") -> str:
    return kb.at(action, slot, val).pack()


OPEN_NEW, OPEN_1 = at(kb.JOIN), at(kb.JOIN, 1)


def _join(kind: str = "new", slot: int = 3) -> Join:
    return Join(slot=slot, id="00000000000000a1", kind=kind, state="waiting", name="Шлюз 3", row=kind != "new",  # type: ignore[arg-type]
                version="5.0.0", kit=False, expires_at=AT, hosts=[], left=3)


@pytest.fixture
def listed(monkeypatch):
    """Список шлюзов — экран другого раздела: здесь подставной, им становится меню после выдачи."""
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))

    async def probe(_ref, **_):
        return rich.para("probe-list"), common.under()
    monkeypatch.setitem(screens._BUILDERS, (kb.LIST_KIND, ADMIN), probe)


def _issued(h) -> list[dict]:
    return [dict(c) for c in h.modules["slots"].calls_of("join_issue")]


def _wire(h) -> None:
    h.modules["slots"].answer_with("join_issue", lambda kind, slot, device, carry_keep: Issued(
        command=CMD, join=_join(kind, slot or 3), replaced=None))


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _edits(h) -> int:
    return len(_card.bodies(h.s))


async def test_the_first_gateway_lists_own_devices_and_the_new_one_issues_at_once(sockdir, listed):
    async with stand(sockdir, served=SERVED, answers={**ANSWERS, "slots": {**ANSWERS["slots"], "list": []}}) as h:
        _wire(h)
        sl = h.modules["slots"]
        await h.press(OPEN_NEW)
        assert words.head("new") in h.shown and words.lead("new") in h.shown
        assert [dict(c) for c in sl.calls_of("candidates")] == [{"slot": None}]
        assert len(sl.calls_of("can_add")) == 1
        assert at(keys.PICK, 0, "21") in _datas(h) and at(keys.FRESH) in _datas(h) and at(keys.SAME) not in _datas(h)
        assert "iPhone &lt;i&gt;" in h.shown and "<i>" not in h.shown and "<code>192.0.2.2</code>" in h.shown
        await h.press(at(keys.FRESH))
        assert _issued(h) == [{"kind": "new", "slot": None, "device": None, "carry_keep": None}], "без вопроса"
        assert any("probe-list" in b for b in _card.bodies(h.s)) and any(CMD in body(m) for m in h.s.tg.sent if m.__api_method__ in ("sendMessage", "editMessageText"))


async def test_with_gateways_in_place_the_new_one_is_a_standby(sockdir):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        await h.press(OPEN_NEW)
        assert words.head("standby") in h.shown and words.lead("standby") in h.shown and words.note() not in h.shown


@pytest.mark.parametrize("can,said", [
    (CanAdd(ok=False, why="max", max=2), words.full(2)),
    (CanAdd(ok=False, why="not_setup", max=2), words.NOT_DEPLOYED),
    (CanAdd(ok=False, why="no_port", max=2), words.CANT_ADD["no_port"]),
    (CanAdd(ok=False, why="no_cidr", max=2), words.CANT_ADD["no_cidr"]),
], ids=["max", "not_setup", "no_port", "no_cidr"])
async def test_a_gateway_that_cannot_be_added_is_said_in_a_window_and_nothing_opens(sockdir, can, said):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        h.modules["slots"].reset("can_add").answer("can_add", can)
        before = _edits(h)
        await h.press(OPEN_NEW)
        assert h.answers[-1] == (toast_cap(said), True) and _edits(h) == before


async def test_a_replacement_names_the_gateway_its_role_and_offers_the_same_again(sockdir):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        await h.press(OPEN_1)
        assert words.head("replace", "Орион") in h.shown and words.lead("replace", "Орион", True) in h.shown
        assert words.note() in h.shown and at(keys.SAME, 1) in _datas(h) and at(keys.FRESH, 1) in _datas(h)
        assert at(kb.CARD, 1) in _datas(h), "путь — через шлюз: в длинном он остаётся, меню вокруг сворачиваются"
        assert [dict(c) for c in h.modules["slots"].calls_of("candidates")] == [{"slot": 1}]
        await h.press(at(kb.JOIN, 2))
        assert words.lead("replace", "Вега (дача)", False) in h.shown


async def test_without_own_devices_the_choice_says_so_and_still_offers_a_new_one(sockdir):
    async with stand(sockdir, served=SERVED, answers={**ANSWERS, "slots": {**ANSWERS["slots"], "candidates": []}}) as h:
        await h.press(OPEN_NEW)
        assert words.NONE in h.shown and at(keys.FRESH) in _datas(h)
        assert not [d for d in _datas(h) if d.startswith(at(keys.PICK)[:-1])]


async def test_a_gateway_of_another_release_line_is_not_offered_a_replacement(sockdir):
    odd = dataclasses.replace(ORION, usable=False)
    async with stand(sockdir, served=SERVED, answers={**ANSWERS, "slots": {**ANSWERS["slots"], "get": odd}}) as h:
        before = _edits(h)
        await h.press(OPEN_1)
        assert h.answers[-1] == (toast_cap(chat.GATEWAY_LINE), True) and _edits(h) == before


async def test_a_removed_gateway_brings_the_list_and_says_so(sockdir, listed):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": "no_slot"})
        await h.press(OPEN_1)
        assert "probe-list" in h.shown and h.answers[-1] == (toast_cap(Toast.no_slot), True)


async def test_a_long_list_turns_pages(sockdir):
    many = [Candidate(id=100 + n, name=f"dev{n:02}", address=f"192.0.2.{n + 10}") for n in range(12)]
    async with stand(sockdir, served=SERVED, answers={**ANSWERS, "slots": {**ANSWERS["slots"], "candidates": many}}) as h:
        await h.press(OPEN_NEW)
        assert "dev09" in h.shown and "dev10" not in h.shown
        await h.press(PageCB(screen=keys.NEW_KIND, ref=0, page=1, back=OPEN_NEW))
        assert "dev10" in h.shown and "dev11" in h.shown and "dev09" not in h.shown


async def test_a_device_question_issues_once_with_the_chosen_device(sockdir, listed):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        _wire(h)
        await h.press(OPEN_NEW)
        await h.press(at(keys.PICK, 0, "22"))
        assert words.device_ask("standby", "MacBook")[0] in h.shown and words.KEEP not in h.shown
        assert at(keys.YES, 0, "22") in _datas(h) and CancelCB(kind=keys.NEW_KIND, ref=0).pack() in _datas(h)
        assert _issued(h) == []
        await h.press(at(keys.YES, 0, "22"))
        assert _issued(h) == [{"kind": "new", "slot": None, "device": 22, "carry_keep": None}]
        await h.press(at(keys.YES, 0, "22"))
        assert len(_issued(h)) == 1 and h.answers[-1] == STALE, "вопрос исполнен — кнопка устарела"


async def test_a_device_removed_meanwhile_is_said_and_the_list_is_read_again(sockdir):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        await h.press(OPEN_NEW)
        h.modules["slots"].reset("candidates").answer("candidates", CANDS[:1])
        await h.press(at(keys.PICK, 0, "22"))
        assert h.answers[-1] == (toast_cap(words.NOT_FOUND), True)
        assert "MacBook" not in h.shown and words.head("standby") in h.shown and at(keys.YES, 0, "22") not in _datas(h)


@pytest.mark.parametrize("taps,carry", [(0, True), (1, False), (2, True)])
async def test_a_replacement_by_another_device_carries_the_ssh_settings_as_chosen(sockdir, listed, taps, carry):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        _wire(h)
        await h.press(OPEN_1)
        await h.press(at(keys.PICK, 1, "21"))
        for _ in range(taps):
            assert at(keys.KEEP, 1) in _datas(h)
            await h.press(at(keys.KEEP, 1))
        assert words.KEEP in h.shown and words.carry(carry, keys.carry(1, carry)) in h.shown
        await h.press(at(keys.YES, 1, "21"))
        assert _issued(h) == [{"kind": "replace", "slot": 1, "device": 21, "carry_keep": carry}]


async def test_without_a_saved_copy_nothing_is_asked_and_nothing_is_carried(sockdir, listed):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        _wire(h)
        h.modules["slots"].reset("keep").answer("keep", Keep(slot=1, state="none", at=None))
        await h.press(OPEN_1)
        await h.press(at(keys.FRESH, 1))
        assert words.fresh_ask("Орион", "Шлюз 3", True)[1] in h.shown and words.KEEP not in h.shown
        await h.press(at(keys.YES, 1, keys.NEW))
        assert _issued(h) == [{"kind": "replace", "slot": 1, "device": None, "carry_keep": False}]


async def test_a_new_device_name_not_known_still_asks(sockdir):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        h.modules["slots"].reset("join_peek").refuse("join_peek", "failed", {"why": "limit", "limit": "max", "max": 2})
        await h.press(OPEN_1)
        await h.press(at(keys.FRESH, 1))
        assert words.fresh_ask("Орион", None, True)[1] in h.shown and at(keys.YES, 1, keys.NEW) in _datas(h)


async def test_the_same_again_asks_and_issues_for_the_same_device(sockdir, listed):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        _wire(h)
        h.modules["slots"].reset("join").answer("join", _join("replace", 1))
        await h.press(OPEN_1)
        await h.press(at(keys.SAME, 1))
        assert words.same_ask("Орион", True, True)[0] in h.shown and words.SUPERSEDES in h.shown
        assert words.KEEP not in h.shown, "тот же шлюз — переносить нечего"
        await h.press(at(keys.YES, 1, keys.AGAIN))
        assert _issued(h) == [{"kind": "same", "slot": 1, "device": None, "carry_keep": None}]


async def test_an_open_join_is_named_only_when_there_is_one(sockdir):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        await h.press(OPEN_1)
        await h.press(at(keys.PICK, 1, "21"))
        assert words.SUPERSEDES not in h.shown


async def test_the_yes_of_a_question_since_replaced_issues_nothing(sockdir, listed):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        _wire(h)
        await h.press(OPEN_NEW)
        await h.press(at(keys.PICK, 0, "21"))
        await h.press(at(keys.PICK, 0, "22"))
        await h.press(at(keys.YES, 0, "21"))
        assert _issued(h) == [] and h.answers[-1] == STALE
        await h.press(at(keys.YES, 0, "22"))
        assert _issued(h) == [] and h.answers[-1] == STALE, "вопрос сменила главная — отвечать не на что"


@pytest.mark.parametrize("first", [at(keys.YES, 0, "21"), at(keys.FRESH)], ids=["question", "new_device"])
async def test_a_second_tap_while_the_command_is_prepared_only_says_so(sockdir, listed, first):
    entered, release = threading.Event(), threading.Event()

    def slow(kind, slot, device, carry_keep):
        entered.set()
        assert release.wait(10)
        return Issued(command=CMD, join=_join(), replaced=None)
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        h.modules["slots"].answer_with("join_issue", slow)
        await h.press(OPEN_NEW)
        await h.press(at(keys.PICK, 0, "21"))
        pressed = asyncio.create_task(h.press(first))
        await until(entered.is_set)
        await h.press(first)
        assert h.answers[-1] == (toast_cap(words.PREPARING), True)
        release.set()
        await pressed
        assert len(_issued(h)) == 1


async def test_a_silent_host_on_issue_is_said_in_the_message_and_the_menu_is_the_list(sockdir, listed):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        h.modules["slots"].refuse("join_issue", "unavailable", SILENT)
        await h.press(OPEN_1)
        await h.press(at(keys.PICK, 1, "21"))
        await h.press(at(keys.YES, 1, "21"))
        notes = [body(m) for m in h.s.tg.sent if m.__api_method__ in ("sendMessage", "editMessageText")]
        assert any(errors.line("host") in n for n in notes) and any("probe-list" in b for b in _card.bodies(h.s))
        assert len(_issued(h)) == 1


@pytest.mark.parametrize("old", ["gwm:pick_list:0:0", "gwm:pick:2:0", "gwm:mark_yes:2:0", "gwm:new_yes:0:1",
                                 "gwm:same_yes:0:1", "set:rt_gw:open::"])
async def test_a_button_of_the_token_wizard_is_stale(sockdir, old):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        await h.press(old)
        assert h.answers == [STALE] and _issued(h) == []


async def test_a_yes_without_the_question_is_stale(sockdir):
    async with stand(sockdir, served=SERVED, answers=ANSWERS) as h:
        await h.press(at(keys.YES, 1, "21"))
        await h.press(at(keys.KEEP, 1))
        assert h.answers == [STALE, STALE] and _issued(h) == []
