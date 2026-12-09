"""Проверки группы `svc` в шаге такта (`observe`): демон обзора, программа обзора, записи соседей.

Цена ошибки: на шлюзе без NAS демон обзора не запущен — а монитор показывает красную строку и совет восстановить то,
чего нет по замыслу; программы обзора нет — и она сама не появится, а проверка молчит, и свои серверы пропадают у
соседей; записи соседей не легли из-за поломки диска — а проверка зелёная.
"""
from __future__ import annotations

from ._make import Scene, handler, peer_svc, record, svc_stand


def _check(checks, code):
    found = [c for c in checks if c.code == code]
    assert len(found) == 1, f"проверка {code}: {len(found)} раз среди {[c.code for c in checks]}"
    return found[0]


def test_with_the_daemon_and_the_browser_in_place_the_own_check_is_green(tmp_path):
    """Опора для случаев ниже: демон и программа обзора на месте — зелёная строка со счётом своих серверов."""
    st, scene, _ = svc_stand(tmp_path)
    _, checks = st.api.observe(scene.probe())
    c = _check(checks, "smb_own")
    assert (c.ok, c.off, c.group) == (True, False, "svc"), c
    assert c.note is not None and c.note.code == "count", c.note


def test_a_stopped_avahi_daemon_turns_the_function_off(tmp_path):
    """Демона нет — функция выключена: строка не идёт на экран (`off`) и не считается ни отказом, ни успехом."""
    st, scene, _ = svc_stand(tmp_path)
    scene.avahi = "inactive"
    _, checks = st.api.observe(scene.probe())
    c = _check(checks, "smb_own")
    assert c.off is True and c.ok is None, f"демон обзора не запущен — а проверка {c}"
    assert c.note is not None and c.note.code == "off", c.note


def test_a_missing_browser_program_is_red(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.ready = False
    _, checks = st.api.observe(scene.probe())
    c = _check(checks, "smb_own")
    assert (c.ok, c.off) == (False, False), f"программы обзора нет — а проверка {c}"
    assert c.note is not None and c.note.code == "missing", c.note


def test_peer_records_that_failed_to_apply_are_red(tmp_path):
    scene = Scene()
    scene.svc_end = ("refused", "input_write")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    _, checks = st.api.observe(scene.probe())
    c = _check(checks, "smb_peers")
    assert c.ok is False, f"записи соседей не легли — а проверка {c}"
    assert c.note is not None and c.note.code == "failed", c.note
