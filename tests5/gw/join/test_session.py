"""Сессия сопряжения на стороне шлюза: приветствие с полями сопряжения, код у обеих сторон один, неверный код и
отказ сервера, секреты ящиком под ключом сопряжения, администратор сервера — администратором шлюза.

Цена ошибки: код на экране шлюза не совпадает с кодом сервера — шлюз не подключить; секреты, открытые чужим
ключом, приняты — чужой становится администратором шлюза; на новых ключах `hello` с номером заявки — сервер не
закрепит смену ключей; перезапуск агента меняет эфемерный ключ — код на экране терминала становится неверным.
"""
from __future__ import annotations

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.gw.rekey.model import Rekey
from awgbot.agent.wire import sas
from awgbot.agent.wire.gwchan.doc import LinkConf

from ._make import (ADMIN_HANDLE, ADMIN_SUBJECT, BOX, CHANNEL_PORT, HOSTNAME, JID, LINK_CONF, ServerSide, paired,
                    restart, server_word, token)


def test_hello_carries_the_pairing_fields_and_the_port_comes_from_the_token(w):
    w.p.api.begin(token(w.st.clock))
    hello = dict(w.p.part.hello())
    assert (hello.get("join"), hello.get("host")) == (JID, HOSTNAME) and hello.get("eph")
    assert w.p.part.port() == CHANNEL_PORT, "порт канала сопряжения не из токена"


def test_without_a_pairing_hello_has_no_pairing_fields(w):
    assert not {"join", "eph", "host"} & set(w.p.part.hello())
    assert w.p.part.port() is None


def test_both_sides_get_one_code(w):
    w.p.api.begin(token(w.st.clock))
    srv = ServerSide(w.p.part.hello())
    w.p.word("join_eph", srv.eph_word(w.st.clock))
    got = w.p.api.progress()
    assert got.phase == "pairing" and sas.normalize(got.code) == srv.code, "код на экране шлюза не тот, что у сервера"


def test_a_new_session_keeps_the_ephemeral_key_until_the_end(w):
    srv = paired(w.st, w.scene, w.p)
    assert ServerSide(w.p.part.hello()).gw_eph == srv.gw_eph, "эфемерная пара сменилась до join_ok"


def test_a_wrong_code_tells_the_tries_left_and_keeps_the_code(w):
    srv = paired(w.st, w.scene, w.p)
    w.p.word("join_wrong", server_word("join_wrong", {"left": 2}))
    got = w.p.api.progress()
    assert got.tries_left == 2 and sas.normalize(got.code) == srv.code, "код пропал с экрана после неверного"


def test_a_refusal_is_told_by_its_code(w):
    paired(w.st, w.scene, w.p)
    w.p.word("join_refused", server_word("join_refused", {"why": "code"}))
    got = w.p.api.progress()
    assert (got.phase, got.why, got.refused_why) == ("refused", "refused", "code")
    assert w.p.api.fresh_uplink() is False


def test_the_right_box_makes_the_server_admin_the_gateway_admin(w):
    srv = paired(w.st, w.scene, w.p)
    assert w.p.api.fresh_uplink() is False, "правило первого аплинка до кода"
    w.p.word("join_ok", srv.ok_word())
    calls = w.scene.identity.calls_of("admin_put")
    assert len(calls) == 1, "администратор сервера не стал администратором шлюза"
    refs = calls[0]["bindings"]
    assert [(r.provider, r.subject, r.handle) for r in refs] == [("telegram", ADMIN_SUBJECT, ADMIN_HANDLE)]
    assert all(isinstance(r, BindingRef) for r in refs)
    assert w.p.api.phase() == "accepted" and w.p.api.fresh_uplink() is True


def test_a_box_under_another_key_is_refused_and_changes_nothing(w):
    srv = paired(w.st, w.scene, w.p)
    w.p.word("join_ok", srv.ok_word(key=b"\x00" * 32))
    assert w.scene.identity.calls_of("admin_put") == [], "секреты чужим ключом приняты"
    assert w.p.api.phase() == "pairing" and w.p.api.fresh_uplink() is False


def test_a_box_with_an_extra_key_is_refused(w):
    srv = paired(w.st, w.scene, w.p)
    w.p.word("join_ok", srv.ok_word(box={**BOX, "token": "DUMMY"}))
    assert w.scene.identity.calls_of("admin_put") == [] and w.p.api.phase() == "pairing"


def test_the_join_side_opens_the_new_keys_with_the_pairing_key_only_after_the_code(w):
    w.p.api.begin(token(w.st.clock))
    srv = ServerSide(w.p.part.hello())
    assert w.p.side.open(srv.link_box()) is None, "ящик открыт до общего секрета"
    w.p.word("join_eph", srv.eph_word(w.st.clock))
    assert w.p.side.open(srv.link_box()) is None, "ящик открыт до подтверждённого кода"
    w.p.word("join_ok", srv.ok_word())
    assert w.p.side.open(srv.link_box()) == LinkConf(conf=LINK_CONF)
    assert w.p.side.open(srv.link_box(key=b"\x00" * 32)) is None, "конфиг новых ключей открыт чужим ключом"


def test_an_admin_not_named_keeps_the_new_keys_closed(w):
    """`admin_put` отказал — фаза остаётся `pairing`, и смена ключей без подтверждённого кода не начинается."""
    srv = paired(w.st, w.scene, w.p)
    w.scene.identity.reset("admin_put").refuse("admin_put", "invalid", {"why": "DUMMY"})
    w.p.word("join_ok", srv.ok_word())
    assert w.p.api.phase() == "pairing"
    assert w.p.side.open(srv.link_box()) is None, "ящик новых ключей открыт без назначенного администратора"


def test_after_a_refusal_the_pairing_key_is_gone(w):
    srv = paired(w.st, w.scene, w.p)
    w.p.word("join_refused", server_word("join_refused", {"why": "cancel"}))
    assert w.p.side.open(srv.link_box()) is None


def test_hello_keeps_the_pairing_while_on_the_token_keys_and_drops_it_after_the_switch(w):
    """Сервер повторит `join_ok` и `link_next` в новой сессии на ключах токена; на новых ключах `hello` с номером
    заявки — сервер не закрепил бы смену."""
    srv = paired(w.st, w.scene, w.p)
    w.p.word("join_ok", srv.ok_word())
    assert dict(w.p.part.hello()).get("join") == JID
    w.p.word("join_ok", srv.ok_word())
    assert w.p.api.phase() == "accepted", "повтор join_ok — отказ"
    w.scene.rk_state = Rekey(phase="switched", key_print="ab12 cd34", auto="join")
    w.scene.rk_busy = True
    assert "join" not in w.p.part.hello()


def test_a_restart_keeps_the_pairing_and_its_code(w):
    """Код живёт в памяти сессии (как в 4.2.0: перезапуск переписывал ход на «жду ответа»); эфемерная пара — в
    записи, поэтому следующий `join_eph` даёт тот же код, а ящик `join_ok` открывается."""
    srv = paired(w.st, w.scene, w.p)
    before = w.p.api.progress()
    p2 = restart(w.st, w.scene)
    got = p2.api.progress()
    assert (got.phase, got.until, got.why, got.tries_left) == (before.phase, before.until, before.why, None)
    assert ServerSide(p2.part.hello()).gw_eph == srv.gw_eph, "перезапуск сменил эфемерный ключ — код на экране неверен"
    p2.word("join_eph", srv.eph_word(w.st.clock))
    assert p2.api.progress() == before, "код после перезапуска не тот, что у сервера"
    p2.word("join_ok", srv.ok_word())
    assert p2.api.phase() == "accepted"


def test_another_line_of_the_server_is_told_as_version_with_the_needed_release(w):
    w.p.api.begin(token(w.st.clock))
    w.scene.joining, w.scene.need = True, "5.1.0"
    got = w.p.api.progress()
    assert (got.why, got.need) == ("version", "5.1.0")


def test_no_events_and_the_code_goes_nowhere_but_the_progress(w):
    srv = paired(w.st, w.scene, w.p)
    w.p.word("join_ok", srv.ok_word())
    assert w.st.events.emitted == [], "у сопряжения на шлюзе событий нет"
    shown = sas.show(srv.code)
    for call in w.scene.channel.calls:
        assert srv.code not in repr(call.args) and shown not in repr(call.args), "код подтверждения ушёл в канал"
