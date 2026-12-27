"""«🔎 Проверить путь» над подставным агентом: вывод — первый непрошедший слой, неузнанное — не «в порядке»; пустой
личный список поломкой не считается и показан счётом; назван шлюз, чей путь проверен; у каждого кода проверки и каждой
причины есть слова и что делать; кнопка — только у включённого доступа со шлюзом.

Цена ошибки: администратор чинит шлюз, когда сломан маршрут на сервере; «в порядке», когда служба хоста молчит или
проверка не дождалась ответа; жёлтый вывод оттого, что человек завёл свой список и ещё ничего из него не открывал;
незнакомая причина роняет экран именно тогда, когда он нужен.
"""
from __future__ import annotations

import dataclasses
import typing

import pytest

from awgbot.agent.routing.model import (BASE_SET, NO_SLOTS, Active, Check, CheckCode, CheckNames, CheckNums, CheckOutcome, CheckWhy,
                                        Doctor)
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import path as words
from awgbot.render.textfmt.atoms import Toast
from tests5.bot.gateways._stand import WORKING, stand
from tests5.bot.profiles import _card

ROOT, PATH = kb.root(), kb.do(kb.ROOT, kb.PATH)


def _check(code: str, outcome: str = "ok", why: str | None = None, *, names: dict | None = None, **nums: int) -> Check:
    return Check(code=code, outcome=outcome, why=why, nums=CheckNums(**nums), names=CheckNames(**(names or {})))


def _set(name: str, count: int) -> Check:
    return _check("set", "ok" if count else "warn", None if count else "empty", names={"set": name}, count=count)


FINE = [_check("link", names={"link": "awg-link-gw"}), _check("selfcheck"), _check("handshake", age=40), _check("table_route"),
        _check("rule"), _check("clamp"), _check("probe", ms=61), _check("hook"), _set(BASE_SET, 1234), _check("acct", grown=5)]


def _with(*changed: Check) -> list[Check]:
    by = {c.code: c for c in changed}
    return [by.get(c.code, c) for c in FINE]


async def _shown(sockdir, checks: list[Check], **routing) -> str:
    async with stand(sockdir, answers={"routing": {"doctor": Doctor(checks=checks), **routing}}) as h:
        await h.press(PATH)
        assert h.answers[0] == (Toast.checking, False), "ответ на нажатие — до проверки"
        return h.shown


async def test_a_whole_path_is_fine_and_names_the_gateway_it_went_through(sockdir):
    shown = await _shown(sockdir, FINE, active=Active(slot=2, switched_at=None, hold=None))
    datas = _card.datas(shown)
    assert words.FINE in shown and "Вега (дача)" in shown and "Орион" not in shown
    assert GwSlotCB(action=kb.CARD, slot=2).pack() in datas and PATH.pack() in datas
    assert all(words.LAYERS[c.code] in shown for c in FINE) and not any(m in shown for m in ("🔴", "🟡", "⚪"))


async def test_the_lowest_broken_layer_is_the_verdict_not_what_broke_after_it(sockdir):
    route, probe = _check("table_route", "fail", "missing"), _check("probe", "warn", "no_policy")
    slow = _check("handshake", "fail", "stale", age=900)
    shown = await _shown(sockdir, _with(route, probe))
    assert words.verdict(route) in shown and words.advice(route) in shown and words.FINE not in shown
    seen, folded = shown.split("<details", 1)
    assert words.line(probe)[0] in seen and words.line(FINE[0])[0] in folded and words.line(probe)[0] not in folded
    shown = await _shown(sockdir, _with(route, slow))
    assert words.verdict(slow) in shown and words.verdict(route) not in shown


async def test_a_failure_above_a_remark_is_still_the_verdict(sockdir):
    note, down = _check("clamp", "warn", "missing"), _check("probe", "fail", "down")
    shown = await _shown(sockdir, _with(note, down))
    assert words.verdict(down) in shown and words.verdict(note) not in shown


async def test_a_silent_host_service_is_unknown_and_the_rest_is_said_to_be_unchecked(sockdir):
    silent = _check("handshake", "unknown", "core", names={"op": "peers.live", "code": "<failed>"})
    shown = await _shown(sockdir, [*FINE[:2], silent])
    assert words.verdict(silent) in shown and words.CUT in shown and words.FINE not in shown
    assert "&lt;failed&gt;" in shown and "<failed>" not in shown


async def test_sizes_that_were_not_read_are_unknown_and_not_a_personal_list(sockdir):
    """Служба хоста замолчала на размерах наборов: проверка `set` без имени набора — не «личный список в порядке»."""
    silent = _check("set", "unknown", "core", names={"op": "nft.sizes", "code": "timeout"})
    shown = await _shown(sockdir, [*FINE[:-2], silent])
    assert words.verdict(silent) in shown and words.CUT in shown
    assert words.FINE not in shown and words.OWN not in shown


async def test_a_failed_selfcheck_ends_the_list(sockdir):
    bad = _check("selfcheck", "fail", "selfcheck", names={"layer": "no_nat", "net": "10.8.0.0/24"})
    shown = await _shown(sockdir, [FINE[0], bad])
    assert words.verdict(bad) in shown and "10.8.0.0/24" in shown and words.CUT in shown


async def test_an_empty_personal_list_is_a_count_not_a_breakage(sockdir):
    shown = await _shown(sockdir, [*FINE[:-1], _set("vpn_u1", 7), _set("vpn_u2", 0), _set("vpn_u3", 0), FINE[-1]])
    label, value = words.own(3, 2)
    assert words.FINE in shown and shown.count(words.OWN) == 1 and label in shown and value in shown


async def test_an_empty_common_list_is_a_remark(sockdir):
    empty = _set(BASE_SET, 0)
    shown = await _shown(sockdir, _with(empty))
    assert words.verdict(empty) in shown and words.FINE not in shown


async def test_no_answer_in_time_is_not_fine(sockdir):
    async with stand(sockdir) as h:
        h.modules["routing"].refuse("doctor", "timeout", {})
        await h.press(PATH)
        assert words.UNANSWERED in h.shown and words.FINE not in h.shown and PATH.pack() in _card.datas(h.shown)


async def test_nothing_carries_the_traffic_and_no_gateway_is_named(sockdir):
    shown = await _shown(sockdir, FINE, active=Active(slot=None, switched_at=None, hold=None))
    assert words.GATEWAY not in shown and words.FINE in shown


@pytest.mark.parametrize("engine, slots, there", [
    (WORKING, None, True),
    (dataclasses.replace(WORKING, enabled=False, working=False, why="disabled"), None, False),
    (dataclasses.replace(WORKING, working=False, why=NO_SLOTS), [], False),
], ids=["on", "off", "no-gateway"])
async def test_the_button_stands_where_there_is_a_path_to_check(sockdir, engine, slots, there):
    said = {"routing": {"engine": engine}, **({} if slots is None else {"slots": {"list": slots}, })}
    async with stand(sockdir, answers=said) as h:
        await h.press(ROOT)
        assert (PATH.pack() in _card.datas(h.shown)) is there


def test_every_code_outcome_and_reason_has_words():
    assert set(words.LAYERS) == set(typing.get_args(CheckCode)) and set(words.MARKS) == set(typing.get_args(CheckOutcome))
    whys = set(typing.get_args(CheckWhy))
    assert set(words.WHY) == whys and set(words.ADVICE) == whys


@pytest.mark.parametrize("why", typing.get_args(CheckWhy))
@pytest.mark.parametrize("code", typing.get_args(CheckCode))
def test_a_reason_without_its_data_still_reads(code, why):
    one = _check(code, "fail", why)
    said = words.note(one)
    assert said and "None" not in said and said in words.verdict(one) and words.advice(one).count("`") == 0
