"""Агент останавливается (`unavailable{why: closing}`): для инструментов терминала это «агент не принимает команды»,
одним местом — связью `Keyed`.

Цена ошибки: команда на останавливающемся агенте повторяет запрос впустую, говорит «исход неизвестен» о запросе,
который заведомо не исполнялся, или кончается отказом с кодом 1 вместо кода 3.
"""
from __future__ import annotations

import pytest

from awgbot.agent.serve import CLOSING
from awgbot.proto.errors import RemoteError
from tools import agentcli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"


class Script:
    """Связь, которая отвечает отказами по порядку и помнит ключи вызовов."""
    via = "agent"

    def __init__(self, *errors: RemoteError) -> None:
        self.errors = list(errors)
        self.keys: list[str | None] = []

    def call(self, method, params=None, *, idem=None, **_kw):
        self.keys.append(idem)
        raise self.errors.pop(0)


def _closing() -> RemoteError:
    return RemoteError("unavailable", {"why": CLOSING}, via="agent")


def _keyed(link: Script) -> agentcli.Keyed:
    return agentcli.Keyed(link, SOCK, sleep=lambda _s: None)  # type: ignore[arg-type]


def test_a_closing_agent_is_absent_at_once_without_a_retry():
    link = Script(_closing())
    with pytest.raises(agentcli.Absent) as got:
        _keyed(link).call("identity.admin")
    assert got.value.closing and not got.value.sent and not got.value.missing
    assert len(link.keys) == 1, "останавливающемуся агенту запрос повторён"


def test_closing_after_a_retry_by_the_deadline_keeps_the_outcome_unknown():
    link = Script(RemoteError("timeout", {}, via="agent"), _closing())
    with pytest.raises(agentcli.Absent) as got:
        _keyed(link).call("identity.admin")
    assert got.value.closing and got.value.sent
    assert len(link.keys) == 2 and link.keys[0] == link.keys[1], "повтор ушёл не под тем же ключом"


def test_the_words_of_closing_are_their_own_and_an_unknown_outcome_comes_first():
    closing = agentcli.absent_text(agentcli.Absent(SOCK, False, closing=True))
    assert closing and closing not in (agentcli.absent_text(agentcli.Absent(SOCK, True)),
                                       agentcli.absent_text(agentcli.Absent(SOCK, False)))
    assert (agentcli.absent_text(agentcli.Absent(SOCK, False, sent=True, closing=True))
            == agentcli.absent_text(agentcli.Absent(SOCK, False, sent=True)))


def test_other_refusals_of_the_agent_stay_refusals():
    link = Script(RemoteError("unavailable", {"why": "DUMMY"}, via="agent"))
    with pytest.raises(RemoteError):
        _keyed(link).call("identity.admin")
    assert len(link.keys) == 1
