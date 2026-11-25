"""Лидер кворума гостя: слово хозяина не по форме годного состава не снимает; повторы узлов в составе отсеиваются."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum import guest_side
from awgbot.agent.reserve.quorum.model import GuestMembers

from ._make import KEY, LOGGER, MEMBERS, WG, codes, make

NONE = (KEY, Event(WG, GuestMembers(None, (), None, 0)))
BAD = {
    "line_letter": {"l": "x"},
    "not_a_sequence": {"members": 7},
    "no_members": {"members": None},
    "node_not_text": {"members": ("a", "b", 7)},
    "node_garbage": {"members": ("a", "b", "zz")},
    "slot_too_far": {"members": ("a", "b", "a59")},
    "foreign_gateway": {"members": ("a", "b", "a1", "b1")},
    "no_leader_node": {"members": ("a", "a1", "a2")},
    "digits_not_a_record": {"timing": "x"},
}


def _boom(*args, **kw):
    raise RuntimeError("DUMMY")


def _voting(tmp_path):
    """Годный состав стоит, один голос уже посчитан."""
    rig = make(tmp_path, epoch=0).word()
    (reply,) = rig.see("a")
    assert reply is not None and (reply.y, reply.v) == (1, 3)
    return rig


def _untouched(rig, st, sent, rules) -> None:
    assert rig.side.phase() == "voting" and rig.side.st_part() == st
    assert rig.sent[sent:] == [] and rig.rules() == rules
    (reply,) = rig.see("a1")
    assert reply is not None and (reply.y, reply.v) == (2, 3), "счёт машины прежний: её не пересобирали"


@pytest.mark.parametrize("bad", list(BAD.values()), ids=list(BAD))
def test_a_word_out_of_shape_does_not_take_the_set_away(tmp_path, caplog, bad):
    """Цена ошибки: одно испорченное слово снимает состав вместе с машиной — право записи без правила лишения."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = _voting(tmp_path)
    st, sent, rules = rig.side.st_part(), len(rig.sent), rig.rules()
    for _ in range(3):
        rig.word(**bad)
    _untouched(rig, st, sent, rules)
    assert codes(caplog).count("guest_set_bad") == 1 and "guest_set_none" not in codes(caplog)
    rig.word()
    rig.word(**bad)
    assert codes(caplog).count("guest_set_bad") == 2, "годное слово закрыло эпизод"
    assert rig.side.st_part() == st


def test_failing_digits_drop_the_word(tmp_path, caplog, monkeypatch):
    """Цена ошибки: сбой разбора цифр уходит в поток канала либо снимает стоящий состав."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = _voting(tmp_path)
    st, sent, rules = rig.side.st_part(), len(rig.sent), rig.rules()
    with monkeypatch.context() as m:
        m.setattr(guest_side, "Timing", SimpleNamespace(of=_boom))
        rig.word()
    _untouched(rig, st, sent, rules)
    assert codes(caplog).count("guest_set_bad") == 1


def test_a_word_without_a_set_closes_the_episode_of_bad_words(tmp_path, caplog):
    """Цена ошибки: после слова без состава новое негодное слово проходит молча."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    rig.word("x").word("x").word(None).word("x")
    assert codes(caplog).count("guest_set_bad") == 2 and codes(caplog).count("guest_set_none") == 1
    assert rig.kinds(KEY) == [WG] and rig.sent[0] == NONE and rig.side.phase() == "waiting"


@pytest.mark.parametrize("l, members", [(None, MEMBERS), (None, 7), ("a", ()), ("a", [])],
                         ids=["no_line", "no_line_no_members", "empty", "empty_list"])
def test_a_word_without_a_set_after_a_set_still_stops_the_voting(tmp_path, caplog, l, members):
    """Цена ошибки: гость отвечает на пробы по составу, который хозяин снял, — слово сочтено негодным."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = _voting(tmp_path)
    rig.word(l, members)
    assert rig.side.phase() == "waiting" and rig.side.st_part() is None
    assert rig.sent[-1] == NONE and rig.see("a", "a1") == [None, None]
    assert codes(caplog).count("guest_set_none") == 1 and "guest_set_bad" not in codes(caplog)


def test_a_repeated_node_votes_once(tmp_path):
    """Цена ошибки: шлюз, названный в составе дважды, один набирает большинство."""
    rig = make(tmp_path, epoch=0).word(members=("a", "b", "a1", "a1", "b", "a"))
    st = rig.side.st_part()
    assert st is not None and st.members == ("a", "b", "a1")
    assert rig.sent[0] == (KEY, Event(WG, GuestMembers("a", ("a", "b", "a1"), None, 8790)))
    (first,) = rig.see("a1")
    assert first is not None and (first.y, first.v) == (1, 2), "один шлюз — один голос из двух"
    (second,) = rig.see("a")
    assert second is not None and (second.y, second.v) == (2, 2)


def test_the_order_of_the_first_mention_is_kept(tmp_path):
    """Цена ошибки: отсев повторов переставляет узлы, и состав гостя расходится с составом линии."""
    rig = make(tmp_path, epoch=0).word(members=("a2", "b", "a2", "a", "a1", "a"))
    st = rig.side.st_part()
    assert st is not None and st.members == ("a2", "b", "a", "a1")
