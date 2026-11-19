"""`say(slot, kind, body)` — слово верхнего модуля в канал слота (`slots.md` II.3, II.5.2 `Rider`): шлюз на связи —
слово ушло в его сессию по словарю провода; не на связи — `False`, без очереди; вид не из семейств верхних (`upd`,
`quorum`, `restore`, `u42`) или тело не по форме — `invalid`.

Слот чужой линии (`say` → `False`) покрыт `base/test_bare_card.py`.

Цена ошибки: набор обновлений считает команду доставленной, а шлюз её не получил (или получает устаревшую команду
из очереди при следующем подключении и обновляется не туда); верхний модуль протаскивает в канал слово чужого
семейства — документ или роль мимо слотов; тело не по форме уходит шлюзу, и шлюз рвёт сессию.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import forms
from awgbot.proto.errors import ApiError
from tests5.slots._make import why
from tests5.wire.gwchan import _make as words

from ._make import until

OTHER_ID = "44556677"


@pytest.mark.parametrize("kind", ["upd", "qask", "rst_done"])
def test_a_word_of_an_upper_family_reaches_a_gateway_on_line(w, kind):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    assert w.slots.say(1, kind, words.body(kind)) is True
    assert conn.take(kind).kind == kind


def test_a_gateway_off_line_gets_false_and_no_queue(w):
    """Шлюз не на связи — `False`; слово не копится: после подключения первым приходит только новое."""
    w.usable_slot(1)
    w.listen()
    assert w.slots.say(1, "upd", words.body("upd")) is False
    conn, _ = w.session(1)
    assert w.slots.say(1, "upd", {**words.body("upd"), "id": OTHER_ID}) is True
    assert conn.take("upd").body["id"] == OTHER_ID, "слово, сказанное без сессии, доставлено позже"


def test_a_gateway_that_left_gets_false(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.close()
    assert until(lambda: not w.slots.channel_alive(1))
    assert w.slots.say(1, "upd", words.body("upd")) is False


@pytest.mark.parametrize("kind", ["role", "cfg", "lists_ok", "need_release", "upd_ack", "hello", "zz_later"])
def test_a_kind_outside_the_upper_families_is_invalid(w, kind):
    """Слова слотов (`role`, `cfg`, `lists_*`, `need_release`), слова шлюза (`upd_ack`, `hello`) и незнакомые."""
    w.usable_slot(1)
    w.listen()
    w.session(1)
    body = words.body(kind) if kind in words.KINDS_WITH_BODY else {}
    with pytest.raises(ApiError) as e:
        w.slots.say(1, kind, body)
    assert e.value.name == "invalid", e.value


def test_a_body_out_of_form_is_invalid(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    body = words.body("upd")
    body.pop("id")
    with pytest.raises(ApiError) as e:
        w.slots.say(1, "upd", body)
    assert e.value.name == "invalid"
    assert w.slots.say(1, "upd", words.body("upd")) is True
    assert conn.take("upd").body["id"] == words.UPD_ID, "слово не по форме ушло шлюзу"


def test_the_form_is_checked_before_the_session(w):
    """Вид и тело сверяются раньше вопроса «на связи ли»: слово не по форме отказывает и без сессии."""
    w.usable_slot(1)
    body = words.body("upd")
    body.pop("id")
    with pytest.raises(ApiError) as e:
        w.slots.say(1, "upd", body)
    assert e.value.name == "invalid"
    with pytest.raises(ApiError) as e:
        w.slots.say(1, "role", {})
    assert e.value.name == "invalid"


def test_a_u42_word_is_carried_to_the_gateway(make):
    w = make(foreign=True)
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    assert w.slots.say(1, "u42_wait", words.body("u42_wait")) is True
    assert conn.take("u42_wait").body == words.body("u42_wait")


def test_a_u42_body_over_its_ceiling_is_invalid(make):
    w = make(foreign=True)
    w.usable_slot(1)
    w.listen()
    w.session(1)
    with pytest.raises(ApiError) as e:
        w.slots.say(1, "u42_wait", {"pad": "x" * (forms.U42_MAX + 1)})
    assert e.value.name == "invalid"


def test_say_to_a_missing_slot(w):
    w.usable_slot(1)
    with pytest.raises(ApiError) as e:
        w.slots.say(5, "upd", words.body("upd"))
    assert why(e) == ("failed", m.NO_SLOT)
