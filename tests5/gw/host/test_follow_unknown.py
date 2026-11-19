"""Перерезолв аплинка по записи (`uplink_follow(name, expect)`), когда служба хоста не ответила: «не узнать» — не
«аплинка нет».

Цена ошибки: повод резерва закрывается окончательным `skip{no_uplink}`; служба хоста на мгновение молчит ровно в
момент переезда (перезапуск, перегрузка) — повод снят, аплинк остаётся на старом адресе до TTL кэша резолвера, и всё
это время у шлюза нет пути к Telegram через сервер.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.reserve import tgvia

from ._make import MOVED_IP, NAME, UPLINK_IF, Scene, host_stand, refusal


def _moved() -> Scene:
    scene = Scene()
    scene.uplink_age(600)
    scene.dns.auth[NAME] = ((MOVED_IP,), 300)
    return scene


def _silent(op: str):
    return refusal(op, "unavailable", "connect", "")


@pytest.mark.parametrize("ops", [("iface.show",), ("link.gw_link_get",), ("link.gw_state", "iface.names")])
def test_a_silent_host_on_the_record_path_is_a_skip_without_a_final_code(tmp_path, ops):
    scene = _moved()
    st, _ = host_stand(tmp_path, scene)
    for op in ops:
        scene.fail(op, _silent(op), times=5)
    got = st.api.uplink_follow(NAME, MOVED_IP)
    assert (got.state, got.why) == ("skip", ""), f"«не узнать» ({ops}) закрыло повод: {got}"
    assert scene.peer_sets == []


def test_once_the_host_answers_again_the_same_reason_sets_the_address(tmp_path):
    scene = _moved()
    st, _ = host_stand(tmp_path, scene)
    scene.fail("iface.show", _silent("iface.show"))
    assert st.api.uplink_follow(NAME, MOVED_IP).why == ""
    got = st.api.uplink_follow(NAME, MOVED_IP)
    assert (got.state, got.why) == ("set", "")
    assert scene.peer_sets[-1][:1] == (UPLINK_IF,) and scene.uplink_live == MOVED_IP


def test_without_an_uplink_the_record_path_is_final(tmp_path):
    scene = _moved()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    assert (st.api.uplink_follow(NAME, MOVED_IP).state, st.api.uplink_follow(NAME, MOVED_IP).why) == \
        ("skip", "no_uplink")


def test_the_reserve_closes_the_reason_on_no_uplink_but_not_on_a_bare_skip():
    """Потребитель повода закрывает его по коду: голый `skip` повод оставляет — его повторят."""
    assert "no_uplink" in tgvia._DONE_SKIPS and "" not in tgvia._DONE_SKIPS
