"""Новые ключи линка не встали, потому что служба хоста не запустила скрипт (`link_not_run`: отвергла конфиг до
прогона или скрипт не запускался): серверу — причина `host`, а не `link_down`.

Цена ошибки: администратор читает «шлюз не принял новые ключи: линк не поднялся», а линк никто не трогал — служба
хоста не взялась за постановку; ищут неполадку линка, которой нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.gw.rekey import link

from ._make import RID, asked_and_ready, server_word


def _failed(why: str, detail: str = "DUMMY") -> Applied:
    return Applied(state="failed", changed=(), how=None, why=why, detail=detail)  # type: ignore[arg-type]


@pytest.mark.parametrize("why, code", [("link_not_run", "host"), ("link_write", "conf"), ("link_refused", "link_down"),
                                       ("no_handshake", "link_down")])
def test_the_wire_reason_follows_the_value_of_the_answer(why, code):
    assert link.why_of(_failed(why)) == code


def test_the_text_of_the_refusal_does_not_decide_the_reason():
    assert link.why_of(_failed("link_refused", "link.gw_link_apply: failed spawn DUMMY")) == "link_down"


def test_no_answer_at_all_is_a_host_refusal():
    assert link.why_of(None) == "host"


def test_the_server_hears_host_when_the_switch_script_never_ran(w):
    asked_and_ready(w.p)
    w.scene.outcomes = [_failed("link_not_run")]
    w.p.word("link_go", server_word("link_go", {"id": RID}))
    assert w.scene.acks()[-1] == (RID, "declined", "host"), w.scene.acks()
