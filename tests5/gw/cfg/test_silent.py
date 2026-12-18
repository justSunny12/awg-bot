"""Администратор и аплинк документа — молча (`gw/cfg/api.py`): источник желаемого — сервер, вопросов на шлюзе нет.
Аплинк ставится по приходу документа, одна попытка на документ; не встал — окончательный отказ, присланное шлюз
хранит (повтор — такт при мёртвом аплинке, `test_tick.py`).

Цена ошибки: новый аплинк при документе не ставится и ждёт, пока шлюз не замолчит, — переезд аплинка стоит; не
поднявшийся аплинк уходит серверу с повтором — сервер гоняет постановку каждый период и роняет рабочий аплинк;
«занято» становится окончательным отказом — документ больше не придёт, аплинк не встанет до смены документа;
не вставшее не записано — такт не вернёт дорогу мёртвому шлюзу; администратор сервера не доезжает до шлюза (в том
числе на пустом) или отказ привязки отвечается «применено».
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.gw.host.model import UplinkPut
from awgbot.agent.kernel.state import table_of
from awgbot.agent.wire.gwchan import doc, prints
from awgbot.proto.errors import ApiError

from ._make import (ADMIN, ADMIN2, APPLIED, MOVED_UPLINK, STANDING_UPLINK, Rig, document, note_codes, refusal, uplink)


def _no_uplink_writes(rig: Rig) -> bool:
    return [w for w in rig.scene.writes() if w.startswith("gwhost.uplink")] == []


# ── администратор ────────────────────────────────────────────────────────────

def test_the_same_admin_descriptor_is_applied_without_a_write(rig):
    ack = rig.send(document(admin=ADMIN))
    assert rig.scene.calls("identity.admin_put") == []
    assert ack is not None and "admin" in ack.applied, ack


def test_a_different_admin_replaces_the_telegram_bindings_by_the_descriptor(rig):
    ack = rig.send(document(admin=ADMIN2))
    [call] = rig.scene.calls("identity.admin_put")
    assert [(b.provider, b.subject, b.handle) for b in call["bindings"]] == [("telegram", "100000002", "admin_two")]
    assert rig.scene.admin_subjects == ("100000002",)
    assert ack is not None and "admin" in ack.applied and not ack.failed and not ack.retry, ack
    [ev] = rig.events.of(APPLIED)
    assert "admin" in ev.fields["sections"], ev.fields


def test_an_admin_without_telegram_bindings_takes_the_descriptor(rig):
    rig.scene.admin_subjects = ()
    ack = rig.send(document(admin=ADMIN))
    assert len(rig.scene.calls("identity.admin_put")) == 1 and rig.scene.admin_subjects == ("100000001",)
    assert ack is not None and "admin" in ack.applied, ack


def test_an_empty_descriptor_takes_the_telegram_bindings_away(rig):
    ack = rig.send(document(admin=()))
    [call] = rig.scene.calls("identity.admin_put")
    assert list(call["bindings"]) == [] and rig.scene.admin_subjects == ()
    assert ack is not None and "admin" in ack.applied, ack


def test_a_repeated_document_writes_the_admin_once(rig):
    for gen in (1, 2, 3):
        rig.send(document(gen=gen, admin=ADMIN2))
    assert len(rig.scene.calls("identity.admin_put")) == 1


def test_an_account_bound_elsewhere_is_a_final_refusal_and_nothing_changes(rig):
    rig.scene.fail["identity.admin_put"] = ApiError("failed", {"why": "bound_elsewhere", "participant": 7})
    ack = rig.send(document(admin=ADMIN2))
    assert ack is not None and "admin" not in ack.applied and ack.retry is False, ack
    assert ack.failed["admin"].c == "admin_bound", ack
    assert rig.scene.admin_subjects == ("100000001",)


def test_any_other_refusal_of_the_admin_names_its_code(rig):
    rig.scene.fail["identity.admin_put"] = ApiError("failed", {"why": "bindings_full"})
    ack = rig.send(document(admin=ADMIN2))
    assert ack is not None and ack.retry is False, ack
    assert (ack.failed["admin"].c, ack.failed["admin"].k) == ("unknown", "bindings_full"), ack


def test_a_document_without_the_admin_section_leaves_the_bindings(rig):
    rig.send(document())
    assert rig.scene.calls("identity.admin_put") == []


# ── аплинк при документе ─────────────────────────────────────────────────────

def test_the_standing_uplink_is_the_same_and_touches_nothing(rig):
    ack = rig.send(document(uplink=STANDING_UPLINK))
    assert _no_uplink_writes(rig)
    assert ack is not None and "uplink" in ack.applied and rig.held() is None, ack


def test_only_new_recognition_keys_are_put_without_the_transaction(rig):
    """Конфиг тот же, сменился прежний ключ признания (окно переезда) — без транзакции аплинка."""
    new = uplink(prev=uplink(twin=True).pubkey)
    ack = rig.send(document(uplink=new))
    [call] = rig.scene.calls("gwhost.uplink_keys_put")
    assert call["up"].prev_pubkey == new.prev_pubkey
    assert rig.scene.calls("gwhost.uplink_put") == []
    assert ack is not None and "uplink" in ack.applied, ack


def test_busy_recognition_keys_ask_the_server_to_repeat(rig):
    rig.scene.fail["gwhost.uplink_keys_put"] = ApiError("busy", {"why": "applying"})
    ack = rig.send(document(uplink=uplink(prev=uplink(twin=True).pubkey)))
    assert ack is not None and ack.retry is True and ack.failed["uplink"].c == "busy", ack
    assert rig.events.kinds() == [], f"временный отказ рассказан человеку: {rig.events.kinds()}"


def test_a_new_uplink_is_put_when_the_document_comes(rig):
    ack = rig.send(document(gen=6, uplink=MOVED_UPLINK))
    [call] = rig.scene.calls("gwhost.uplink_put")
    assert prints.uplink_print(call["up"]) == prints.uplink_print(MOVED_UPLINK) and call["fresh"] is False
    assert ack is not None and "uplink" in ack.applied and ack.gen == 6 and not ack.failed, ack
    [ev] = rig.events.of(APPLIED)
    assert "uplink" in ev.fields["sections"], ev.fields
    assert rig.held() is None
    assert rig.scene.calls("gwhost.reassert") == [], "полный прогон обвязки не первому аплинку"


def test_the_first_uplink_of_a_gateway_joined_by_command_is_put_fresh_and_reasserted(rig):
    s = rig.scene
    s.up, s.phase = None, "linked"
    ack = rig.send(document(uplink=MOVED_UPLINK))
    [call] = s.calls("gwhost.uplink_put")
    assert call["fresh"] is True
    assert [a["why"] for a in s.calls("gwhost.reassert")] == ["first_uplink"], s.journal
    assert ack is not None and "uplink" in ack.applied, ack


def test_without_any_uplink_a_gateway_not_joined_by_command_is_not_fresh(rig):
    s = rig.scene
    s.up, s.phase = None, None
    rig.send(document(uplink=MOVED_UPLINK))
    [call] = s.calls("gwhost.uplink_put")
    assert call["fresh"] is False


@pytest.mark.parametrize("state,note", [("refused", "uplink_refused"), ("reverted", "uplink_reverted"),
                                        ("revert_failed", "uplink_revert_failed"),
                                        ("revert_pending", "uplink_revert_pending")])
def test_an_uplink_that_did_not_stand_is_a_final_refusal_and_is_held(rig, state, note):
    rig.scene.up_put = UplinkPut(state=state, why="no_handshake", detail="DUMMY")      # type: ignore[arg-type]
    d = document(gen=5, uplink=MOVED_UPLINK)
    ack = rig.send(d)
    assert ack is not None and ack.retry is False, "не поднявшийся аплинк сервер стал бы ставить каждый период"
    assert "uplink" in ack.failed and "uplink" not in ack.applied, ack
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == [note], ev.fields
    got = rig.held()
    assert got is not None and (got.server, got.gen, got.digest) == (prints.uplink_print(MOVED_UPLINK), 5, d.hash)
    assert got.up == MOVED_UPLINK and got.told is False


@pytest.mark.parametrize("fail,code", [(ApiError("busy", {"why": "applying"}), "busy"),
                                       (refusal("link.gw_uplink_apply"), "host")])
def test_a_transaction_that_did_not_go_is_retried_by_the_server_and_held(rig, fail, code):
    rig.scene.fail["gwhost.uplink_put"] = fail
    ack = rig.send(document(gen=4, uplink=MOVED_UPLINK))
    assert ack is not None and ack.retry is True and ack.failed["uplink"].c == code, ack
    assert rig.events.of(APPLIED) == [], "временный отказ рассказан человеку"
    got = rig.held()
    assert got is not None and got.gen == 4


def test_one_put_per_document_and_the_next_document_puts_again(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=1, uplink=MOVED_UPLINK))
    rig.tick(seconds=60)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1, "живой аплинк переставлен без нового документа"
    rig.scene.up_put = UplinkPut(state="applied")
    ack = rig.send(document(gen=2, uplink=MOVED_UPLINK, server=doc.ServerSec(name="srv-two")))
    assert len(rig.scene.calls("gwhost.uplink_put")) == 2
    assert ack is not None and "uplink" in ack.applied and rig.held() is None, ack


def test_the_held_value_follows_the_last_document(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=1, uplink=MOVED_UPLINK))
    third = uplink("wg3.example.org:43125")
    d = document(gen=2, uplink=third)
    rig.send(d)
    got = rig.held()
    assert got is not None and got.up == third and (got.gen, got.digest) == (2, d.hash)


def test_a_document_equal_to_the_standing_drops_the_held_value(rig):
    """Присланное встало иначе (руками, прогоном обвязки): следующий документ с ним совпадает — запись прочь."""
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=1, uplink=MOVED_UPLINK))
    rig.scene.up = MOVED_UPLINK
    ack = rig.send(document(gen=2, uplink=MOVED_UPLINK, server=doc.ServerSec(name="srv-two")))
    assert ack is not None and "uplink" in ack.applied and rig.held() is None, ack


def test_a_document_without_the_uplink_section_drops_the_held_value(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=1, uplink=MOVED_UPLINK))
    rig.send(document(gen=2))
    assert rig.held() is None


def test_an_unread_standing_uplink_is_retried_and_keeps_the_held_value(rig):
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=1, uplink=MOVED_UPLINK))
    rig.scene.gwhost.reset("uplink_conf").raises("uplink_conf", refusal("link.gw_uplink_conf"))
    ack = rig.send(document(gen=2, uplink=uplink("wg3.example.org:43125")))
    assert ack is not None and ack.retry is True and ack.failed["uplink"].c == "host", ack
    got = rig.held()
    assert got is not None and got.gen == 1 and got.up == MOVED_UPLINK


def test_a_memo_of_the_former_question_in_the_base_mutes_nothing(rig):
    """Запись «оставить своё» прежнего вида, оставшаяся в базе, ничего не значит: присланный аплинк ставится."""
    con = rig.st.kernel.conn()
    with rig.st.kernel.tx(immediate=True, owner="gw.cfg"):
        con.execute(f"INSERT OR REPLACE INTO {table_of('agent.gw.cfg')} (key, value, updated_at) VALUES (?, ?, ?)",
                    ("declined", json.dumps({"uplink": prints.uplink_print(MOVED_UPLINK),
                                             "admin": prints.admin_print(ADMIN2)}), "2026-01-01T00:00:00+00:00"))
    rig.send(document(uplink=MOVED_UPLINK, admin=ADMIN2))
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1 and len(rig.scene.calls("identity.admin_put")) == 1


# ── секреты ─────────────────────────────────────────────────────────────────

def test_secrets_of_a_document_reach_neither_events_nor_answers(rig):
    rig.scene.up_put = UplinkPut(state="refused", why="bad_conf", detail="DUMMY")
    rig.send(document(uplink=MOVED_UPLINK, env={"CLIENT_SUBNET": "bad"}))
    rig.send(document(gen=8, uplink=MOVED_UPLINK))
    told = repr([(e.kind, e.fields) for e in rig.events.emitted]) + repr(rig.scene.acks())
    assert "PrivateKey" not in told, told


def test_the_document_that_ends_the_pairing_still_tells_an_uplink_that_did_not_stand(rig):
    # повторное подключение того же шлюза: разделы совпали, аплинк документа не встал — пояснение не глушится тем,
    # что этот документ довёл сопряжение (говорит о шлюзе только сервер, другого слова не будет)
    rig.scene.phase = "linked"
    rig.scene.up_put = UplinkPut(state="refused", why="no_handshake", detail="DUMMY")      # type: ignore[arg-type]
    ack = rig.send(document(gen=5, uplink=MOVED_UPLINK))
    assert ack is not None and "uplink" in ack.failed, ack
    assert rig.scene.phase == "done", "документ на постоянных ключах не довёл сопряжение"
    [ev] = rig.events.of(APPLIED)
    assert ev.fields["sections"] == [] and note_codes(ev.fields) == ["uplink_refused"], ev.fields
