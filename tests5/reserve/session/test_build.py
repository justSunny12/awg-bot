"""Сборка сеанса: приёмник на каждый вид слова, кроме служебных, — ровно один; без приёмника — ошибка сборки."""
from __future__ import annotations

import pytest

from awgbot.agent.wire.pair import words

from ._make import ROUTED, build_session, make


def test_the_routed_kinds_are_every_pair_kind_but_the_five_the_session_answers_itself():
    """Цена ошибки: стенд разошёлся бы со словарём провода, и тест сборки проверял бы не тот перечень."""
    assert set(ROUTED) | {"hello", "need_release", "ack", "ping", "pong"} == set(words.KINDS)
    assert len(ROUTED) == len(words.KINDS) - 5


def test_a_session_builds_over_a_route_for_every_kind(tmp_path):
    """Цена ошибки: модуль резерва не поднимается вовсе — пары нет ни у кого."""
    rig = make(tmp_path)
    for op in ("say", "alive", "peer_st", "st_changed", "you", "gw_seen", "endpoint", "endpoint_put", "run",
               "liveness", "endpoint_tick"):
        assert callable(getattr(rig.session, op, None)), f"у сеанса нет операции договора {op}"


@pytest.mark.parametrize("missing", ["st", "go_req", "jev", "qmem", "pkg", "pair_hello", "gone"])
def test_a_kind_without_a_route_is_a_build_error(tmp_path, missing):
    """Цена ошибки: слово без приёмника молча пропадает — переезд, журнал или кворум ждут ответа, которого не будет."""
    rig = make(tmp_path, build=False)
    del rig.routes[missing]
    with pytest.raises(Exception):
        build_session(rig)
