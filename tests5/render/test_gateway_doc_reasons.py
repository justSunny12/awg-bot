"""Пояснения итога документа у бота шлюза — причиной словами по коду (`reason`, `key`, `n`), текст системы — следом
в скобках моноширинно; итог, ждавший долга, — закрывающей строкой; у сервера — событие о невернувшемся аплинке.

Цена ошибки: человек читает «не применилась: ошибка» при известной причине либо код провода; итог, сложившийся
после отказа, остаётся неотменённой тревогой; сообщение сервера о невернувшемся аплинке теряет текст системы или
показывает код.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from awgbot.proto import events as ev
from awgbot.render import events
from awgbot.render.gateway import doc, why

TZ = timezone(timedelta(hours=3))
OS = "DUMMY <b>x</b>"

CFG_NOTES = {"env_failed": {"names": "client_subnet, link"}, "env_unreverted": {"names": "env"}, "bot_failed": {}}


@pytest.mark.parametrize("code", sorted(CFG_NOTES))
def test_a_cfg_note_says_the_reason_in_words_and_the_system_text_after(code):
    base = {"code": code, "os": OS, **CFG_NOTES[code]}
    got = doc.note_line({**base, "reason": "link_down", "key": "no_handshake", "n": 90})
    words = why.cfg_why("link_down", "no_handshake", 90)
    assert words and words in got and "no_handshake" not in got and "link_down" not in got
    assert "(<code>DUMMY &lt;b&gt;x&lt;/b&gt;</code>)" in got
    assert got != doc.note_line(base), "причина не изменила строку"
    assert doc.note_line({**base, "reason": "host"}) != got, "слова разных кодов не различаются"


@pytest.mark.parametrize("code", ["uplink_refused", "uplink_revert_failed"])
def test_an_uplink_note_says_the_plumbing_code_in_words(code):
    got = doc.note_line({"code": code, "os": OS, "reason": "conf_rejected"})
    assert why.uplink_why("conf_rejected") in got and "conf_rejected" not in got


@pytest.mark.parametrize("code", sorted(CFG_NOTES))
def test_a_note_without_a_reason_or_words_is_as_before(code):
    base = {"code": code, "os": OS, **CFG_NOTES[code]}
    assert doc.note_line({**base, "reason": "no_such_code"}) == doc.note_line(base)


def test_the_settled_note_is_a_line_of_its_own():
    got = doc.note_line({"code": "env_settled"})
    assert got and "\n" not in got and got not in doc.note_line({"code": "env_failed", "os": OS})


def test_the_server_says_the_unreverted_uplink_with_the_system_text_line():
    tmpl = events.find(ev.evt_gateway_uplink_unreverted, "", "admin")
    assert tmpl is not None
    got = tmpl.marked({"slot": {"id": 3, "name": "Шлюз"}, "os": OS}, TZ).split("\n")
    assert len(got) == 2 and got[1] == "<code>DUMMY &lt;b&gt;x&lt;/b&gt;</code>"
    assert "unreverted" not in got[0]
    assert len(tmpl.marked({"slot": {"id": 3, "name": "Шлюз"}}, TZ).split("\n")) == 1
