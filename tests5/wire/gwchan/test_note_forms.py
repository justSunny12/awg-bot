"""Слова уведомления шлюза серверу: `note` (шлюз) и `note_ack` (сервер) — формы полей и место на проводе.

Цена ошибки: уведомление с полями в пределе очереди не укладывается в строку конверта — шлюз не отдаст его никогда;
имя события не по форме каталога доходит до приёма сервера; кнопка не по форме уходит в чат администратора;
незнакомая причина отказа роняет слово целиком, и шлюз ждёт ответа, которого не будет.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds, notes
from awgbot.proto.events_records import FIELDS_MAX

from . import _make


def _note(**over):
    return {**_make.body("note"), **over}


def test_the_notes_words_are_of_their_family_and_sides_and_only_in_a_plain_session():
    assert (kinds.WORDS["note"].side, kinds.WORDS["note_ack"].side) == ("gateway", "server")
    assert {kinds.family("note"), kinds.family("note_ack")} == {"notes"}
    assert kinds.WORDS["note"].phase == ("live",) and kinds.WORDS["note_ack"].phase == ("live",)
    assert kinds.NOTE_WHY == ("form", "full")


@pytest.mark.parametrize("name", ["evt_gateway", "gateway_link_down", "evt_Gateway_link", "evt_" + "a_" * 30 + "b"])
def test_an_event_name_out_of_the_catalog_form_refuses_the_word(name):
    with pytest.raises(kinds.WordError) as e:
        kinds.build("note", _note(kind=name))
    assert e.value.field == "kind"


@pytest.mark.parametrize("variant", ["Calm", "calm-x", "a" * 49])
def test_a_variant_out_of_the_catalog_form_refuses_the_word(variant):
    with pytest.raises(kinds.WordError) as e:
        kinds.build("note", _note(variant=variant))
    assert e.value.field == "variant"


def test_an_empty_variant_is_no_variant():
    assert kinds.build("note", _note(variant=""))["variant"] == ""


def test_the_buttons_keep_only_well_formed_ones_once_and_no_more_than_eight():
    raw = ["gw:retry", "gw:retry", "Gw:x", "gw:" + "x" * 40, 5, *[f"gw:b{i}" for i in range(10)]]
    got = kinds.build("note", _note(actions=raw))["actions"]
    assert got == ["gw:retry", "gw:b0", "gw:b1", "gw:b2"]
    assert len(kinds.build("note", _note(actions=[f"gw:b{i}" for i in range(12)]))["actions"]) == notes.ACTIONS_MAX


def test_fields_are_an_object_within_the_limit_of_a_queue_row_in_signs():
    edge = {"t": "x" * (FIELDS_MAX - len(json.dumps({"t": ""})))}
    assert kinds.build("note", _note(fields=edge))["fields"] == edge
    with pytest.raises(kinds.WordError):
        kinds.build("note", _note(fields={"t": "x" * FIELDS_MAX}))
    with pytest.raises(kinds.WordError):
        kinds.build("note", _note(fields=["x"]))


def test_fields_beyond_the_bytes_limit_are_refused_whole_and_not_cut():
    wide = {"t": "語" * (notes.FIELDS_BYTES // 3 + 1)}                  # три байта на знак: знаков меньше предела
    assert len(json.dumps(wide, ensure_ascii=False)) <= FIELDS_MAX
    with pytest.raises(kinds.WordError) as e:
        kinds.build("note", _note(fields=wide))
    assert e.value.field == "fields"


def test_a_note_with_fields_at_the_bytes_limit_fits_a_line_of_the_envelope():
    text = "語" * ((notes.FIELDS_BYTES - 64) // 3)                      # три байта на знак — у самого предела
    body = kinds.build("note", _note(fields={"t": text}, actions=[f"gw:b{i}" for i in range(8)]))
    assert len(json.dumps(body["fields"], ensure_ascii=False).encode()) <= notes.FIELDS_BYTES
    line = envelope.pack(b"\x01" * 32, "note", body, now=2.0 ** 40, seq=2 ** 40, pad=kinds.WORDS["note"].pad,
                         nonce=b"\x02" * envelope.NONCE_BYTES)
    assert len(line) <= envelope.MAX_LINE


def test_an_unknown_refusal_of_the_server_is_dropped_and_the_answer_stays():
    got = kinds.parse("server", {"t": "note_ack", "n": 3, "at": _make.MOMENT, "ok": False, "why": "later"})
    assert dict(got.body) == {"n": 3, "at": _make.MOMENT, "ok": False}
