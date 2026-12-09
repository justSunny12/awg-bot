"""VPN-транзит, когда строки юнита обвязки не прочитаны (`gw.host.env()` отказал): «не узнать» — не «выключено».

Цена ошибки: миг молчания службы хоста — и экран, монитор и сервер видят «VPN-транзит выключен»: серия `lan`
монитора принимает это за норму (ложный отбой тревоги), сервер получает «выключено» на привезённые фиды и не шлёт их
снова до новой сессии, а своя задача списков считает это провалом.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import reasons

from ._make import Scene, handler, lan_stand, lists_word, probe, refusal


def _env_unread(scene: Scene) -> None:
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env", "unavailable", "connect"))


def test_an_unread_unit_keeps_the_last_transit_and_says_unread(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    before, _ = st.api.observe(probe(scene))
    assert before is not None
    _env_unread(scene)
    transit, checks = st.api.observe(probe(scene))
    assert transit == before, "строки юнита не прочитаны — а транзит забыт (для экрана и монитора — «выключен»)"
    assert st.api.state() == before, "прочитанное прошлым тактом стёрто"
    (c,) = checks
    assert (c.code, c.ok, c.group) == ("transit", None, "lan"), c
    assert c.note is not None and c.note.code == "unread", c.note


def test_feeds_over_an_unread_unit_are_a_host_refusal_not_off(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    _env_unread(scene)
    handler(part, "lists")(lists_word())
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False
    assert reasons.parse_reason("lists", ack.get("why")).c == "host", "юнит не прочитан — а серверу «выключено»"
    assert scene.feeds == {} and scene.lists_runs == [], "фиды легли, хотя не узнано, включён ли VPN-транзит"


def test_the_lists_tick_over_an_unread_unit_stays_idle(tmp_path):
    """Не узнано, включён ли VPN-транзит, — своя задача никуда не ходит и провала не засчитывает."""
    st, scene, _ = lan_stand(tmp_path)
    scene.online = False                                            # канал фидов не возит: такт пошёл бы качать сам
    _env_unread(scene)
    for _ in range(4):
        st.tick("gw.lan.lists")
    assert scene.lists_runs == [], "юнит не прочитан — а такт пошёл качать списки"
    assert st.events.kinds() == [], "юнит не прочитан — а такт засчитал провалы"
    scene.gw_host.reset("env").answer_with("env", scene._env)
    st.tick("gw.lan.lists")
    assert scene.lists_runs == [False], "юнит прочитан снова — а такт так и не пошёл качать"
