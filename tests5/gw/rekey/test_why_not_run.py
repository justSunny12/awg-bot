"""Новые ключи линка не встали, потому что служба хоста не запустила скрипт (`failed{read | write | spawn}`): серверу —
причина `host`, а не `link_down`.

Цена ошибки: администратор читает «шлюз не принял новые ключи: линк не поднялся», а линк никто не трогал — служба
хоста не смогла запустить скрипт; ищут неполадку линка, которой нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.gw.rekey import link

from ._make import RID, asked_and_ready, server_word


def _refused(detail: str) -> Applied:
    return Applied(state="failed", changed=(), how=None, why="link_refused", detail=detail)


@pytest.mark.parametrize("why", ["read", "write", "spawn"])
def test_a_script_that_never_ran_is_a_host_refusal(why):
    assert link.why_of(_refused(f"link.gw_link_apply: failed {why} DUMMY")) == "host"


@pytest.mark.parametrize("detail", ["fail DUMMY script said no", "link.gw_link_apply: invalid conf DUMMY", ""])
def test_a_script_that_refused_or_a_conf_refused_before_the_run_stays_link_down(detail):
    assert link.why_of(_refused(detail)) == "link_down"


def test_the_server_hears_host_when_the_switch_script_never_ran(w):
    asked_and_ready(w.p)
    w.scene.outcomes = [_refused("link.gw_link_apply: failed spawn DUMMY")]
    w.p.word("link_go", server_word("link_go", {"id": RID}))
    assert w.scene.acks()[-1] == (RID, "declined", "host"), w.scene.acks()
