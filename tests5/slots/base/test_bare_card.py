"""Слот чужой линии — «голая карточка» (`slots.md` II.12, II.13; правила 47, 48, 51): что о нём читается, какие
действия ему закрыты кодом `line`, какие решения записываются до его возвращения; обновление кнопкой карточки —
только при поставщике `ForeignUpdate`.

Слот стенд кладёт так, как его кладёт программа переноса 4.2.x (ключ «чужая линия» с `told = false`).

Цена ошибки: шлюз 4.2, не обновившийся вместе с сервером, считается рабочим (маршрутизация ведёт через него
VPN-транзит, кворум ждёт его голоса, ему уходят документ и смена ключей, которых он не поймёт); или наоборот —
слот пропадает из перечня и линк, по которому шлюз должен скачать обновление, снимается; карточка показывает
кнопку «обновить», которой нечего делать, или прячет её, когда переходный пакет может обновить шлюз; состояние,
положенное переносом, будит администратора событием на каждый шлюз.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from awgbot.proto.release import VERSION
from tests5.wire.gwchan import _make as words

from .._make import link_name, moment, why
from tests5.kit.clock import T0


def _card(w, *, version="4.2.0", **kw):
    w.usable_slot(1)
    w.transfer_slot(2, version=version, **kw)
    w.trail.clear()


# ── что читается ─────────────────────────────────────────────────────────────

def test_the_slot_stays_in_the_list_unusable(w):
    _card(w)
    assert [(s.id, s.usable) for s in w.slots.list()] == [(1, True), (2, False)]
    assert w.slots.get(2).usable is False


def test_the_channel_tells_the_other_line(w):
    _card(w)
    ch = w.slots.channel(2)
    assert ch.other == m.OtherLine(version="4.2.0", line=None, need=VERSION, gateway=True, since=moment(T0),
                                   updatable=False)
    assert ch.online is False


def test_an_unknown_version_is_none_not_empty(w):
    """Выпуск не прочитан переносом — `None`: показ скажет «версия не известна», а не пустую строку."""
    _card(w, version=None)
    assert w.slots.channel(2).other.version is None


def test_a_usable_slot_has_no_other_line(w):
    _card(w)
    assert w.slots.channel(1).other is None


def test_the_state_from_the_transfer_tells_nothing(w):
    """Состояние, положенное переносом (`told = false`), не даёт события: о шлюзах в ходе обновления говорит
    переходный пакет."""
    _card(w)
    w.slots.channel(2)
    w.slots.list()
    assert w.events("slots").kinds() == []


# ── из чего исключён ─────────────────────────────────────────────────────────

def test_rekey_is_refused_with_the_needed_release(w):
    _card(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.rekey(2)
    assert why(e) == ("failed", m.LINE)
    assert e.value.data.get("need") == VERSION
    assert "link.slot_rekey" not in w.trail.names("core"), "ключи выпущены шлюзу, который их не поймёт"


def test_rekey_and_token_lists_do_not_name_the_slot(w):
    _card(w)
    assert 2 not in w.slots.rekey_slots() and 1 in w.slots.rekey_slots()
    assert 2 not in w.slots.token_slots() and 1 in w.slots.token_slots()


def test_words_of_upper_modules_do_not_go(w):
    """У слота чужой линии сессии нет: `say` — `False`, а не отказ."""
    _card(w)
    assert w.slots.say(2, "upd", words.body("upd")) is False


def test_the_subnet_link_does_not_take_the_slot(w):
    _card(w, lan=["192.168.60.0/24"], lan_mode=True)
    assert w.slots.peers(2).off == "line"


def test_the_link_stays_open_without_transit(w):
    """Линк и канал открыты — шлюз должен прийти снова после обновления; транзита через него нет."""
    _card(w, lan=["192.168.60.0/24"], lan_mode=True)
    facts = {f.link: f for f in w.slots.fw_links()}
    assert link_name(2) in facts, "линк слота чужой линии выпал из таблицы файервола"
    assert facts[link_name(2)].transit is False
    assert w.slots.channel_ports().port is not None


def test_the_sections_are_not_asked_for_the_slot(w):
    """Разделы резерва зовутся только для пригодного слота."""
    _card(w)
    w.slots.channel_touch()
    asked = [a["slot"] for a in w.trail.of("sections.of")]
    assert 2 not in asked, "резерв собирал разделы шлюзу другой линии"


# ── решения записываются ─────────────────────────────────────────────────────

def test_label_and_prefer_are_written(w):
    _card(w)
    with w.admin_acts():
        w.slots.label(2, "дача")
        w.slots.prefer(2)
    s = w.slots.get(2)
    assert (s.label, s.preferred, s.usable) == ("дача", True, False)


def test_no_bot_is_written_and_waits_for_the_gateway(w):
    _card(w)
    with w.admin_acts():
        assert w.slots.bot_off(2) is False, "шлюз чужой линии назван «на связи»"
    assert w.slots.bot(2).off is True


def test_the_slot_can_be_removed(w):
    _card(w)
    with w.admin_acts():
        w.slots.remove(2)
    assert [s.id for s in w.slots.list()] == [1]


# ── обновление кнопкой карточки ──────────────────────────────────────────────

def test_without_a_provider_the_card_has_no_update(w):
    _card(w)
    assert w.slots.channel(2).other.updatable is False
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.update_start(2)
    assert why(e) == ("failed", m.NO_UPDATE)


def test_with_a_provider_that_can_the_card_updates(make):
    w = make(foreign=True)
    _card(w)
    assert w.slots.channel(2).other.updatable is True
    assert {"slot": 2} in w.trail.of("foreign_update.can")
    with w.admin_acts():
        w.slots.update_start(2)
    assert w.trail.of("foreign_update.start") == [{"slot": 2}]


def test_a_provider_that_cannot_now_gives_no_update(make):
    w = make(foreign=True)
    _card(w)
    w.up.set("foreign_update.can", False)
    assert w.slots.channel(2).other.updatable is False
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.update_start(2)
    assert why(e) == ("failed", m.NO_UPDATE)
    assert w.trail.of("foreign_update.start") == []


def test_the_provider_refusal_is_given_as_is(make):
    w = make(foreign=True)
    _card(w)
    w.up.fail("foreign_update.start", ApiError("failed", {"why": "DUMMY_step"}))
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.update_start(2)
    assert why(e) == ("failed", "DUMMY_step"), "отказ поставщика подменён своим"


def test_a_usable_slot_is_not_updated_by_the_card(make):
    w = make(foreign=True)
    _card(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.update_start(1)
    assert why(e) == ("failed", m.NO_UPDATE)
    assert w.trail.of("foreign_update.start") == [], "пригодный слот обновлялся кнопкой карточки"
