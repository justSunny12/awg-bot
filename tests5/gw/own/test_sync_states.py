"""Положения синхронизации своих списков («связи нет», «сервер не отвечает»), «не узнать» в шаге такта и правка,
пережившая перезапуск агента между правкой и отправкой.

Цена ошибки: правки копятся без связи, а экран говорит «ждём ответа сервера» — администратор ищет поломку на
сервере, а не в канале; сервер старого выпуска молчит на правки — и экран не подсказывает его обновить; миг молчания
службы хоста в такте — «синхронизация выключена» на экране; агент перезапустился сразу после правки — правка
потеряна, у других шлюзов домена нет, а на этом он есть.
"""
from __future__ import annotations

from datetime import datetime

from ._make import Scene, own_stand, refusal, restart, server_now, synced


def _own_check(checks):
    (c,) = [c for c in checks if c.code == "own_lists"]
    return c


def test_edits_waiting_without_a_link_are_no_link(tmp_path):
    st, scene, part = own_stand(tmp_path, Scene(online=False))
    synced(st, scene, part, {})
    st.api.edit("add", ("a.example.org", "b.example.org"))
    own, checks = st.api.observe(scene.probe())
    assert (own.sync, own.pending) == ("no_link", 2), own
    c = _own_check(checks)
    assert c.ok is None and c.note is not None and (c.note.code, c.note.number) == ("no_link", 2), c
    assert st.api.state() == own


def test_edits_sent_and_unanswered_for_long_are_stale_server(tmp_path):
    """Правки ушли, сервер не отвечает каноном — минуту это «ждём ответа», час — «сервер не отвечает»."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    st.api.edit("add", ("a.example.org",))
    assert scene.events(), "опора: правка ушла серверу"
    st.clock.shift(minutes=1)
    own, checks = st.api.observe(scene.probe())
    assert own.sync == "pending", f"минута без ответа — уже не «ждём ответа»: {own.sync}"
    st.clock.shift(hours=1)
    own, checks = st.api.observe(scene.probe())
    assert own.sync == "stale_server", f"час без ответа сервера — а положение {own.sync}"
    c = _own_check(checks)
    assert c.ok is None and c.note is not None and c.note.code == "stale_server", c


def test_waiting_for_the_server_gives_the_same_check_tick_after_tick(tmp_path):
    """Пояснение «сервер не отвечает» несёт момент отправки, а не минуты ожидания: замер монитора с ним не
    переписывается каждый такт, пока ждём."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    sent = st.clock.moment()
    st.api.edit("add", ("a.example.org",))
    st.clock.shift(hours=1)
    first = _own_check(st.api.observe(scene.probe())[1])
    st.clock.shift(minutes=3)
    again = _own_check(st.api.observe(scene.probe())[1])
    assert first.note is not None and first.note.code == "stale_server", first
    assert again == first, f"ожидание сервера меняет проверку каждый такт: {first} → {again}"
    assert first.note.number is None and first.note.since is not None
    assert datetime.fromisoformat(first.note.since) == datetime.fromisoformat(sent)


def test_an_unread_unit_in_the_tick_step_keeps_the_last_state_and_says_unread(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    before, _ = st.api.observe(scene.probe())
    assert before.active is True and before.sync != "off"
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env", "unavailable", "connect"))
    own, checks = st.api.observe(scene.probe())
    assert own == before, f"строки юнита не прочитаны — а состояние {own.sync}, а не прежнее"
    assert st.api.state() == before
    (c,) = checks
    assert (c.code, c.ok, c.group) == ("own_lists", None, "own"), c
    assert c.note is not None and c.note.code == "unread", c.note


def test_an_edit_survives_a_restart_between_the_edit_and_the_send(tmp_path):
    """Правка без связи, затем агент перезапустился: новый процесс над той же базой отдаёт её при открытии сессии."""
    st, scene, part = own_stand(tmp_path, Scene(online=False))
    synced(st, scene, part, {})
    st.api.edit("add", ("a.example.org",))
    assert scene.events() == [], "опора: без связи правка не ушла"
    _, part2 = restart(st, scene)
    scene.online = True
    part2.opened(server_now())
    assert [(d, k) for _, _, d, k in scene.events()] == [("a.example.org", "vpn")], \
        "правка, сделанная до перезапуска, не ушла серверу при открытии сессии"
