"""Разделы резерва и кворума: исключение не отказа соседа не обрывает документ.

Цена ошибки: исключение из `gw.reserve` (сокет зонда, ошибка тела) обрывает весь документ — env, почта и бот уже
применены, а ответ `cfg_ack` не ставится, памятка и итог не пишутся: сервер узнает об исходе только повторной
доставкой.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan import doc

from ._make import document, link_conf, mail, quorum_sec, reserve_sec


@pytest.mark.parametrize("op,section", [("reserve.section_put", "reserve"), ("reserve.quorum_put", "quorum")])
@pytest.mark.parametrize("error", [OSError(113, "DUMMY no route"), RuntimeError("DUMMY body"), KeyError("k")])
def test_an_unexpected_exception_fails_only_its_section_and_the_document_gets_its_answer(rig, op, section, error):
    rig.scene.box = None
    rig.scene.fail[op] = error
    d = document(gen=9, server=doc.ServerSec(name="srv-one"),
                 link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821")), mail=mail(), reserve=reserve_sec(),
                 quorum=quorum_sec())
    ack = rig.send(d)
    assert ack is not None, "исключение раздела оборвало документ — ответа серверу нет"
    assert ack.failed[section].c == "unknown", ack.failed
    assert ack.failed[section].k == type(error).__name__
    assert not ack.failed[section].d, "текст исключения ушёл серверу"
    other = "quorum" if section == "reserve" else "reserve"
    assert {"env", "link", "mail", other} <= set(ack.applied) and section not in ack.applied, ack
    assert set(ack.failed) == {section}, ack.failed
    assert "reserve.quorum_put" in rig.scene.writes(), "раздел после сорвавшегося не применялся"


def test_a_refusal_of_the_neighbour_is_still_a_host_reason(rig):
    from ._make import refusal
    rig.scene.fail["reserve.section_put"] = refusal("link.rsv_up")
    ack = rig.send(document(reserve=reserve_sec()))
    assert ack is not None and ack.failed["reserve"].c == "host", ack
