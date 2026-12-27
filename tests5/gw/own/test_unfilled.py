"""Отметка «набор адресов не перестроен»: помощник записал свои списки, а набор не перестроил (`fill_skipped`).

Цена ошибки: канон от сервера лёг, `own_ack` ушёл «применено», проверка — «сверено», а трафик к домену, перенесённому
в туннель, идёт мимо VPN, и нигде этого не видно; либо наоборот — канон с предупреждением становится отказом, и
сервер шлёт его снова без конца; либо отметка не снимается и панель вечно красная.
"""
from __future__ import annotations

from ._make import Scene, handler, own_set, own_stand, synced


def _own_check(checks):
    (c,) = [c for c in checks if c.code == "own_lists"]
    return c


def _canon(part, items, ver):
    handler(part, "own_set")(own_set(items, ver=ver, upto=("", 0)))


def _unfilled_stand(tmp_path, scene: Scene | None = None):
    """Канон от сервера применён на пустом шлюзе, помощник предупредил `fill_skipped`."""
    scene = scene or Scene()
    scene.warns["landomain"] = ("fill_skipped",)
    st, scene, part = own_stand(tmp_path, scene)
    _canon(part, {"a.example.org": "vpn"}, ver=1)
    assert scene.calls("lan.domain_sync"), "опора: канон дошёл до помощника"
    return st, scene, part


def test_a_canon_with_a_skipped_fill_is_applied_and_marked(tmp_path):
    st, scene, part = _unfilled_stand(tmp_path)
    acks = scene.said("own_ack")
    assert acks and acks[-1]["ok"] is True, "канон с ненаполненным набором стал отказом — сервер пришлёт его снова"
    own, checks = st.api.observe(scene.probe())
    c = _own_check(checks)
    assert (c.ok, c.group) == (False, "own") and c.note is not None and c.note.code == "unfilled", c
    assert own.unfilled is True and own.sync == "synced", own
    assert st.api.state() == own


def test_a_clean_sync_clears_the_mark(tmp_path):
    st, scene, part = _unfilled_stand(tmp_path)
    scene.warns["landomain"] = ()
    _canon(part, {"a.example.org": "vpn", "b.example.org": "ru"}, ver=2)
    assert len(scene.calls("lan.domain_sync")) == 2, "опора: второй канон дошёл до помощника"
    own, checks = st.api.observe(scene.probe())
    c = _own_check(checks)
    assert c.ok is True and c.note is not None and c.note.code == "synced", c
    assert own.unfilled is False


def test_another_warning_sets_no_mark(tmp_path):
    scene = Scene()
    scene.warns["landomain"] = ("uplink_unseen",)
    st, scene, part = own_stand(tmp_path, scene)
    _canon(part, {"a.example.org": "vpn"}, ver=1)
    own, checks = st.api.observe(scene.probe())
    assert _own_check(checks).note.code == "synced" and own.unfilled is False


def test_a_canon_without_a_helper_call_keeps_the_mark(tmp_path):
    """Списки уже те же — помощник не зовётся, и набор от этого перестроенным не стал."""
    st, scene, part = _unfilled_stand(tmp_path)
    scene.warns["landomain"] = ()
    _canon(part, {"a.example.org": "vpn"}, ver=2)
    assert len(scene.calls("lan.domain_sync")) == 1, "опора: списки те же — помощник не звался"
    own, checks = st.api.observe(scene.probe())
    assert own.unfilled is True and _own_check(checks).note.code == "unfilled"


def test_a_refused_sync_keeps_the_mark_and_the_failure_goes_first(tmp_path):
    st, scene, part = _unfilled_stand(tmp_path)
    scene.ends["landomain"] = ("refused", "write_reverted")
    _canon(part, {"a.example.org": "vpn", "b.example.org": "vpn"}, ver=2)
    own, checks = st.api.observe(scene.probe())
    assert own.unfilled is True and own.sync == "failed", own
    assert _own_check(checks).note.code == "failed"
    scene.ends.pop("landomain")
    scene.warns["landomain"] = ()
    _canon(part, {"a.example.org": "vpn", "b.example.org": "vpn"}, ver=3)
    own, checks = st.api.observe(scene.probe())
    assert own.unfilled is False and _own_check(checks).note.code == "synced", own


def test_an_edit_with_a_skipped_fill_sets_the_mark_and_a_clean_edit_clears_it(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    scene.warns["landomain"] = ("fill_skipped",)
    assert st.api.edit("add", ("a.example.org",)).unfilled is True
    own, checks = st.api.observe(scene.probe())
    assert own.unfilled is True and _own_check(checks).note.code == "unfilled"
    scene.warns["landomain"] = ()
    st.api.edit("add", ("b.example.org",))
    own, checks = st.api.observe(scene.probe())
    assert own.unfilled is False and _own_check(checks).note.code != "unfilled"


def test_an_edit_of_non_domains_only_keeps_the_mark(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    scene.warns["landomain"] = ("fill_skipped",)
    st.api.edit("add", ("a.example.org",))
    scene.warns["landomain"] = ()
    st.api.edit("add", ("bad domain!",))
    own, _ = st.api.observe(scene.probe())
    assert own.unfilled is True


def test_the_mark_goes_before_a_queue_without_a_link(tmp_path):
    st, scene, part = own_stand(tmp_path, Scene(online=False))
    synced(st, scene, part, {})
    scene.warns["landomain"] = ("fill_skipped",)
    st.api.edit("add", ("a.example.org",))
    own, checks = st.api.observe(scene.probe())
    assert own.sync == "no_link" and own.unfilled is True, own
    c = _own_check(checks)
    assert c.ok is False and c.note.code == "unfilled", c


def test_the_tick_keeps_the_mark_and_switching_off_does_not_clear_it(tmp_path):
    st, scene, part = _unfilled_stand(tmp_path)
    for _ in range(2):
        st.api.observe(scene.probe())
        st.api.tick(None)
    assert st.api.state().unfilled is True, "сверка такта сняла отметку вызова помощника"
    scene.lan_mode = False
    own, checks = st.api.observe(scene.probe())
    assert own.sync == "off" and own.unfilled is True and checks == ()
    scene.lan_mode = True
    own, checks = st.api.observe(scene.probe())
    assert own.unfilled is True and _own_check(checks).note.code == "unfilled"


def test_no_record_is_no_mark(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    own, checks = st.api.observe(scene.probe())
    assert own.unfilled is False and st.api.state().unfilled is False
    assert _own_check(checks).note.code == "synced"


def test_the_mark_is_seen_before_the_first_tick(tmp_path):
    st, _, _ = _unfilled_stand(tmp_path)
    assert st.api.state().unfilled is True, "отметка канона не видна до первого такта"


def test_an_edit_before_the_first_canon_marks_over_first(tmp_path):
    scene = Scene()
    scene.warns["landomain"] = ("fill_skipped",)
    st, scene, _ = own_stand(tmp_path, scene)
    st.api.edit("add", ("a.example.org",))
    own, checks = st.api.observe(scene.probe())
    assert own.sync == "first" and own.unfilled is True, own
    c = _own_check(checks)
    assert c.ok is False and c.note.code == "unfilled", c


def test_the_tick_neither_writes_the_mark_nor_takes_the_write_lock(tmp_path, monkeypatch):
    """Такт идёт без замка модуля: запиши он отметку — переписал бы её значением, прочитанным до канона или правки."""
    from awgbot.agent.gw.own.store import UNFILLED, Store
    from awgbot.agent.kernel.db import Kernel
    st, scene, part = _unfilled_stand(tmp_path)
    keys: list[str] = []
    immediate: list[bool] = []
    put, put_text, tx = Store.put, Store.put_text, Kernel.tx

    def rec_put(self, key, value):
        keys.append(key)
        return put(self, key, value)

    def rec_put_text(self, key, value):
        keys.append(key)
        return put_text(self, key, value)

    def rec_tx(self, *a, **kw):
        immediate.append(bool(kw.get("immediate")))
        return tx(self, *a, **kw)

    monkeypatch.setattr(Store, "put", rec_put)
    monkeypatch.setattr(Store, "put_text", rec_put_text)
    monkeypatch.setattr(Kernel, "tx", rec_tx)
    st.api.observe(scene.probe())
    st.api.tick(None)
    assert not any(immediate), "такт взял замок записи с первой строки"
    scene.vpn.add("b.example.org")                       # правка мимо агента: такту есть что писать (очередь — под замком)
    st.api.observe(scene.probe())
    st.api.tick(None)
    assert keys, "опора: такт писал в хранилище"
    assert UNFILLED not in keys, f"такт записал отметку: {keys}"
