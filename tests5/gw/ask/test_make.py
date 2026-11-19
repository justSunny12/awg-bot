"""Самопроверка подставного владельца вопросов: он ведёт себя как владелец по договору `Asker`, иначе тесты
`gw.ask` проверяли бы выдумку стенда."""
from __future__ import annotations

import pytest

from awgbot.agent.gw.ask.model import Answered
from awgbot.proto.errors import ApiError

from ._make import PRINT_A, PRINT_B, Owner, owners, question


def test_the_owner_names_its_sections_and_its_hanging_questions():
    o = Owner(("uplink", "admin", "mail"))
    o.hang(question("mail"))
    o.hang(question("uplink"))
    assert o.port.sections() == ("uplink", "admin", "mail")
    assert [q.section for q in o.port.pending()] == ["uplink", "mail"]


def test_the_owner_answers_its_question_once_and_calls_closed():
    o = Owner(("link",))
    closed: list[tuple[str, str]] = []

    class Ask:
        def closed(self, section, how):
            closed.append((section, how))
    o.ask = Ask()
    o.hang(question("link"))
    assert o.port.answer("link", PRINT_A, True) == Answered(section="link", accepted=True)
    assert closed == [("link", "answered")]
    with pytest.raises(ApiError) as e:
        o.port.answer("link", PRINT_A, True)
    assert (e.value.name, e.value.data) == ("failed", {"why": "stale"})


def test_the_owner_refuses_another_print():
    o = Owner(("mail",))
    o.hang(question("mail", PRINT_B))
    with pytest.raises(ApiError):
        o.port.answer("mail", PRINT_A, False)
    assert "mail" in o.hanging


def test_the_owner_refuses_a_call_out_of_the_port_signature():
    o = Owner(("mail",))
    with pytest.raises(AssertionError):
        o.port.answer("mail", PRINT_A)


def test_the_three_owners_cover_the_queue_once():
    seen = [s for o in owners() for s in o.sections]
    assert sorted(seen) == sorted(set(seen)) and len(seen) == 7
