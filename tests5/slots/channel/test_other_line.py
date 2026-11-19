"""Шлюз формы 5.x другой линии выпусков (`slots.md` I.2, I.6, II.12; II.11 п. 39, 47, 48): одно слово
`need_release{nonce, need, line}` и закрытая сессия; слот — «голая карточка» с выпуском и линией шлюза; событие
`evt_gateway_line_other` — на смену состояния; первое `hello` линии сервера снимает состояние (`evt_gateway_line_back` —
только если вход давал событие). Состояние, положенное программой переноса (`told = false`), событий не даёт.

Цена ошибки: шлюз другой линии получает документ и смену ключей, которых не поймёт, или стучится без ответа и не
узнаёт, что ему нужен выпуск; администратору на каждое переподключение такого шлюза приходит одно и то же
сообщение; шлюз, обновившийся до линии сервера, остаётся «голой карточкой» и VPN-транзит через него не идёт;
после переноса с 4.2 каждый шлюз будит администратора событием, о котором уже говорит переходный пакет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.release import LINE, VERSION
from tests5.slots._make import moment

from ._make import again, events, fields, until

NEWER = ("6.0.0", "6.0.2")          # линия и выпуск шлюза новее сервера
OLDER = ("4.8.0", "4.8.0")          # линия и выпуск шлюза старше линии сервера (форма 5.x)


def _other(w, gw, line_agent):
    """Приветствие другой линии; ответ — первое (и единственное) слово сервера, соединение закрыто."""
    line, agent = line_agent
    conn = w.connect(1, again(gw, line=line, agent=agent))
    conn.hello()
    word = conn.take()
    assert conn.closed(), "после «нужен выпуск» сервер не закрыл сессию"
    assert [x.kind for x in conn.got] == ["need_release"], "шлюзу другой линии ушло что-то кроме «нужен выпуск»"
    return word


def _bare(w, n=1):
    return until(lambda: w.slots.channel(n).other is not None and not w.slots.get(n).usable)


@pytest.mark.parametrize("line_agent", [NEWER, OLDER])
def test_a_gateway_of_another_line_gets_need_release_and_nothing_else(w, line_agent):
    gw = w.usable_slot(1)
    w.listen()
    word = _other(w, gw, line_agent)
    assert (word.body["need"], word.body["line"]) == (VERSION, LINE)
    assert word.body.get("nonce"), "в первом слове сервера нет его нонса"
    assert _bare(w)
    assert w.trail.of("rider.upd.opened") == [], "верхние услышали сессию со шлюзом другой линии"
    assert w.slots.channel_alive(1) is False


def test_a_newer_gateway_waits_for_the_server(w):
    """Линия шлюза новее: обновляться серверу, до линии шлюза (`need` — она сама)."""
    gw = w.usable_slot(1)
    w.listen()
    _other(w, gw, NEWER)
    assert _bare(w)
    assert w.slots.channel(1).other == m.OtherLine(version="6.0.2", line="6.0.0", need="6.0.0", gateway=False,
                                                   since=moment(w.clock.now()), updatable=False)
    got = events(w, "evt_gateway_line_other")
    assert [(e.variant, fields(e)) for e in got] == [("server", {"slot": 1, "version": "6.0.2",
                                                                      "need": "6.0.0"})]


def test_an_older_gateway_is_the_one_to_update(w):
    gw = w.usable_slot(1)
    w.listen()
    _other(w, gw, OLDER)
    assert _bare(w)
    other = w.slots.channel(1).other
    assert (other.version, other.line, other.need, other.gateway) == ("4.8.0", "4.8.0", VERSION, True)
    got = events(w, "evt_gateway_line_other")
    assert [(e.variant, fields(e)) for e in got] == [("gateway", {"slot": 1, "version": "4.8.0",
                                                                       "need": VERSION})]


def test_the_same_state_again_tells_nothing_new(w):
    gw = w.usable_slot(1)
    w.listen()
    _other(w, gw, NEWER)
    _other(w, gw, NEWER)
    assert len(events(w, "evt_gateway_line_other")) == 1, "событие на каждое переподключение шлюза"


def test_a_new_release_of_the_same_other_line_is_a_change_and_keeps_since(w):
    gw = w.usable_slot(1)
    w.listen()
    _other(w, gw, NEWER)
    assert _bare(w)
    since = w.slots.channel(1).other.since
    w.clock.shift(hours=1)
    _other(w, gw, ("6.0.0", "6.0.3"))
    assert until(lambda: w.slots.channel(1).other.version == "6.0.3")
    assert w.slots.channel(1).other.since == since, "момент входа в состояние сдвинулся с новым выпуском"
    assert [e.fields["version"] for e in events(w, "evt_gateway_line_other")] == ["6.0.2", "6.0.3"]


def test_the_gateway_back_on_the_server_line_is_usable_and_told_once(w):
    gw = w.usable_slot(1)
    w.listen()
    _other(w, gw, NEWER)
    assert _bare(w)
    back = again(gw, line=LINE, agent=VERSION)
    w.session(1, back)
    assert w.slots.get(1).usable is True and w.slots.channel(1).other is None
    assert until(lambda: events(w, "evt_gateway_line_back"))
    w.session(1, again(back))
    got = events(w, "evt_gateway_line_back")
    assert [fields(e) for e in got] == [{"slot": 1, "version": VERSION}], "отбой не один раз"
    # верхние слышат открытие последними, после слов частей: ждать факта, а не читать сразу за `session`
    assert until(lambda: w.trail.of("rider.upd.opened") == [{"slot": 1, "version": VERSION}] * 2)


def test_a_transferred_slot_comes_back_without_events(w):
    """Состояние, положенное переносом (`told = false`), снимается первым `hello` линии сервера молча."""
    w.transfer_slot(1)
    w.listen()
    w.session(1, again(w.gws[1], line=LINE, agent=VERSION))
    assert w.slots.get(1).usable is True and w.slots.channel(1).other is None
    assert w.events("slots").kinds() == [], "состояние переноса дало событие"


def test_a_transferred_slot_meeting_another_line_tells(w):
    """Вход в другое состояние (выпуск 5.x другой линии вместо записанного переносом) — смена: событие."""
    w.transfer_slot(1)
    w.listen()
    _other(w, w.gws[1], NEWER)
    assert until(lambda: w.slots.channel(1).other.line == "6.0.0")
    assert len(events(w, "evt_gateway_line_other")) == 1

