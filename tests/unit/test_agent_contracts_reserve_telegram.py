"""Договоры модулей reserve и channels.telegram: каждая операция переносима проводом и
закрыта с провода — их зовут только модули агента своего процесса; кроме чтений входа бота и
экранов резерва (раздел, карточка, экран роли администратора второго сервера) и кнопок хода
переезда и возврата, открытых ровно своим ролям.

Цена ошибки: операция пары, открытая с провода, — пауза голосования или смена
поколения ключа переезда по чужому слову; операция канала — передача бота сервера
второй стороне или её отзыв без переезда; тип, который кодек не переносит, —
договор, который нельзя будет вынести за процесс.
"""
from __future__ import annotations

import importlib
import typing

import pytest

from awgbot.agent.access.policy import POLICY
from awgbot.agent.channels.telegram import model as tg
from awgbot.agent.reserve import model as rm
from awgbot.proto import codec
from awgbot.proto.codec import MethodCodec
from awgbot.proto.ops import kind_of, ops_of

pytestmark = pytest.mark.unit

MODULES = ("reserve", "channels.telegram")
READS = {"reserve.away_guard", "reserve.refusal", "reserve.hosting", "reserve.pair_alive", "reserve.after_version",
         "reserve.main_status", "reserve.gw_sections", "reserve.fenced", "reserve.pult", "channels.telegram.check",
         "reserve.unpaired", "reserve.card", "reserve.emergency", "reserve.pairing", "reserve.self_admin",
         "reserve.peer_admin", "reserve.code_prompt", "reserve.guest_state", "reserve.move_ask", "reserve.return_ask",
         "reserve.force_ask", "reserve.evict_ask", "reserve.c9_wait", "reserve.rearm_ask", "reserve.guest_card",
         "reserve.dns", "reserve.toggles", "reserve.accept_check"}
# чтения входа бота: о каждом, кто пишет, — и о постороннем, только из чата
OPEN = {"reserve.fenced", "reserve.pult"}
# экраны бота, только из чата: строка главной и раздел «🛟 Резерв» — администратору; экран роли и
# приглашение кода — и администратору второго сервера; отметка «открыл бот» — только ему
SCREENS = {"reserve.main_status": {"admin"}, "reserve.unpaired": {"admin"}, "reserve.card": {"admin"},
           "reserve.emergency": {"admin"}, "reserve.pairing": {"admin"}, "reserve.self_admin": {"admin"},
           "reserve.peer_admin": {"admin", "peer_admin"}, "reserve.code_prompt": {"admin", "peer_admin"},
           "reserve.peer_admin_opened": {"peer_admin"},
           "reserve.guest_state": {"admin"},                    # первая строка главной гостевого экземпляра
           # кнопки хода переезда и возврата, пульт, «не ждать», возврат записи гостю, карточка и просьба
           # гостевого экземпляра — администратору
           **{f"reserve.{op}": {"admin"} for op in (
               "move_ask", "move", "return_ask", "return_start", "force_ask", "force", "evict_ask", "evict",
               "pult_give", "c9_wait", "c9_drop", "rearm_ask", "rearm", "guest_card", "guest_back")},
           # «🌐 DNS-запись», тумблеры и действия раздела — администратору
           **{f"reserve.{op}": {"admin"} for op in (
               "dns", "toggles", "ready_put", "rf_mine_put", "return_put", "code_show", "code_shown", "code_renew",
               "code_mail", "dns_provider_next", "dns_token_put", "dns_check", "invite", "invite_message_put",
               "pair_code", "invite_cancel", "accept_check", "accept_go", "unpair")}}


def _ops() -> dict[str, typing.Callable[..., object]]:
    out: dict[str, typing.Callable[..., object]] = {}
    for module in MODULES:
        api = importlib.import_module(f"awgbot.agent.{module}.api").Api
        out.update({f"{module}.{name}": fn for name, fn in ops_of(api, module).items()})
    return out


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner=name.rpartition(".")[0])


def test_every_operation_has_a_policy_record_and_no_record_is_left_without_an_operation():
    named = {n for n in POLICY if n.rpartition(".")[0] in MODULES}
    assert named == set(_ops()), sorted(named ^ set(_ops()))


@pytest.mark.parametrize("name", sorted(set(_ops()) - OPEN - set(SCREENS)))
def test_every_operation_is_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name


@pytest.mark.parametrize("name", sorted(SCREENS))
def test_the_screen_operations_are_open_exactly_to_their_roles(name):
    rule = POLICY[name]
    assert set(rule.roles) == SCREENS[name] and not rule.anyone and not rule.unclaimed, name
    assert rule.via == {"telegram"}, name


@pytest.mark.parametrize("name", sorted(OPEN))
def test_the_entry_reads_of_the_bot_are_open_only_from_the_chat(name):
    rule = POLICY[name]
    assert rule.anyone and not rule.roles and not rule.unclaimed and rule.via == {"telegram"}, name


def test_the_reads_and_the_actions_are_told_apart():
    assert {n for n, fn in _ops().items() if kind_of(fn) == "read"} == READS


def test_the_answers_make_a_round_trip():
    samples = [
        rm.AwayVerdict(why="hosting", peer="DUMMY"),
        rm.Refusal(why="away", peer="DUMMY"),
        rm.AfterVersion(out=True, inn=False, line=True, back=False, peer="DUMMY", version="5.0.0", floor="5.0.0",
                        peer_version="4.2.0", peer_floor="4.0.0"),
        rm.MainStatus(peer="DUMMY", dot="wait", variant="not_ready", why="DUMMY"),
        rm.GwSections(reserve="{}", quorum=None),
        rm.GwView(view="see", since="", generation=1, epoch=2, polynomial=3),
        rm.Spare(kind="peer", verdict="path", no_backup="wait"),
        tg.Ready(state="ready", port=8443, sources=4),
        tg.Handed(state="idle"),
        tg.Taken(state="retry", tries=100, stuck=True),
        tg.Verdict(owner="unknown"),
        tg.HookInfo(url="", pending=0),
    ]
    for sample in samples:
        assert codec.decode(type(sample), codec.encode(type(sample), sample)) == sample, sample


@pytest.mark.parametrize("wire", [
    {"owner": "server"},                                 # получателя с таким именем нет
    {"owner": "mine", "pending": -1},
    {"owner": "mine", "queue": 3},                       # лишнее поле
])
def test_a_verdict_out_of_form_is_refused(wire):
    from awgbot.proto.errors import ApiError
    with pytest.raises(ApiError):
        codec.decode(tg.Verdict, wire)
