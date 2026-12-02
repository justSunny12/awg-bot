"""Поля события «обновление шлюза не удалось» — образцы, снятые на прежнем коде: причина кодом, текст системы
под своим ключом `os`, вариант — почему пришла команда.

Цена ошибки: экран и письмо о сорванном обновлении шлюза теряют причину или версию, которой не хватает, а
занятый шлюз (сервер повторит команду сам) будит человека событием.
"""
from __future__ import annotations

from types import SimpleNamespace

from awgbot.agent.gw.upd import ack


class _Events:
    def __init__(self) -> None:
        self.got: list[tuple[str, str, dict[str, object]]] = []

    def emit(self, kind: str, variant: str, fields: dict[str, object]) -> None:
        self.got.append((kind, variant, fields))


def _said(cmd: dict[str, object]) -> list[tuple[str, str, dict[str, object]]]:
    events = _Events()
    ack._say_failed(SimpleNamespace(events=events), cmd)
    return events.got


def test_a_refused_step_carries_its_code_the_missing_version_and_the_system_text():
    cmd = {"target": "5.0.1", "prev": "5.0.0", "state": "refused", "tries": 1, "reason": "older", "k": "5.0.0",
           "detail": "dpkg: exit 1", "why": "catchup"}
    assert _said(cmd) == [("evt_gateway_update_failed", "retry",
                           {"version": "5.0.1", "state": "refused", "tries": 1, "prev": "5.0.0", "reason": "older",
                            "need": "5.0.0", "os": "dpkg: exit 1"})]


def test_a_bare_failure_of_the_fleet_has_only_the_version_state_and_tries():
    assert _said({"target": "5.0.1"}) == [("evt_gateway_update_failed", "fleet",
                                           {"version": "5.0.1", "state": "failed", "tries": 0})]


def test_a_reason_without_a_needed_version_does_not_carry_one():
    cmd = {"target": "5.0.1", "state": "failed", "tries": 3, "reason": "apt", "k": "5.0.0"}
    assert _said(cmd) == [("evt_gateway_update_failed", "fleet",
                           {"version": "5.0.1", "state": "failed", "tries": 3, "reason": "apt"})]


def test_a_busy_gateway_is_not_told():
    assert _said({"target": "5.0.1", "reason": "busy", "detail": "lock"}) == []
    assert _said({"target": "5.0.1", "reason": "rekey"}) == []


def test_an_unread_busy_state_is_told_as_a_failure_of_the_host_service():
    got = _said({"target": "5.0.1", "state": "failed", "reason": "host", "k": "connect", "detail": "DUMMY"})
    assert [(e[2].get("reason"), e[2].get("os")) for e in got] == [("host", "DUMMY")]


def test_a_generation_refusal_carries_both_generations():
    cmd = {"target": "5.0.1", "state": "refused", "reason": "generation", "n": 3, "generation": 2}
    assert _said(cmd) == [("evt_gateway_update_failed", "fleet",
                           {"version": "5.0.1", "state": "refused", "tries": 0, "reason": "generation",
                            "release_generation": 3, "generation": 2})]


def test_generations_are_carried_only_with_their_code_and_only_when_both_are_known():
    other = _said({"target": "5.0.1", "state": "refused", "reason": "digest", "n": 3, "generation": 2})
    zero = _said({"target": "5.0.1", "state": "refused", "reason": "generation", "n": 3, "generation": 0})
    for got in (other, zero):
        assert not {"generation", "release_generation"} & set(got[0][2]), got
