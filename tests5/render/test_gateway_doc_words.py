"""Слова итога документа конфигурации шлюза (`evt_gateway_cfg_applied`) — по договору события: разделы и строки
обвязки строчными именами, пояснения — записями `{code, os?, names?}`.

Цена ошибки: администратор шлюза видит сырые имена ключей («применено: client_subnet, admin_ips») или словарь
вместо пояснения («{'code': 'mail_ok'}»); незнакомый код роняет показ всего итога.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import Callable, get_args

import pytest

from awgbot.agent.gw.cfg.model import DocNote
from awgbot.agent.wire.gwchan.doc import ENV_KEYS, SectionName
from awgbot.proto import events as ev
from awgbot.render import events
from awgbot.render.gateway import doc

TZ = timezone(timedelta(hours=3))
NAMES = tuple(get_args(SectionName)) + tuple(k.lower() for k in ENV_KEYS)
CODES = tuple(get_args(DocNote))
WHY = "DUMMY: причина <b>системы</b>"


def _shown(fields: dict[str, object]) -> str:
    tmpl = events.find(ev.evt_gateway_cfg_applied, "", "admin")
    assert tmpl is not None
    return tmpl.marked(fields, TZ)


def test_the_dictionary_knows_names_only_in_the_event_form():
    assert all(k == k.lower() for k in doc.HUMAN), "ключи обвязки — строчными, как их называет событие"


@pytest.mark.parametrize("name", NAMES)
def test_every_section_and_setting_line_is_said_in_words(name):
    got = _shown({"sections": [name], "notes": []})
    assert got == doc.head([doc.HUMAN[name]]) and doc.HUMAN[name] in got
    assert name not in got


def test_the_head_lists_everything_in_words_in_order():
    got = _shown({"sections": list(NAMES), "notes": []})
    assert got.endswith("применено: " + ", ".join(doc.HUMAN[n] for n in NAMES))


@pytest.mark.parametrize("code", CODES)
def test_every_note_code_is_a_line_of_words(code):
    got = doc.note_line({"code": code, "os": WHY, "names": "client_subnet, link"})
    assert got.strip()
    assert "{" not in got and "'code'" not in got and code not in got
    assert "client_subnet" not in got


# пояснение → строка прежнего шлюза на тех же входах (причина, о чём)
PRIOR: dict[str, Callable[[], str]] = {
    "env_failed": lambda: doc.env_failed(["client_subnet", "link"], WHY),
    "mail_ok": lambda: doc.MAIL_OK,
    "mail_check_failed": lambda: doc.mail_failed(doc.mail_why(WHY), doc.MAIL_FIX_TAIL),
    "bot_failed": lambda: doc.token_failed(WHY),
    "uplink_recovered": lambda: doc.ROLLED_BACK["interrupted"],
    "uplink_recover_failed": lambda: doc.ROLLBACK_FAILED["interrupted"],
    "uplink_emergency": lambda: doc.emergency(False),
    "uplink_emergency_same": lambda: doc.emergency(True),
    "uplink_refused": lambda: doc.uplink_refused(WHY),
    "uplink_reverted": lambda: doc.UPLINK_REVERTED,
    "uplink_revert_failed": lambda: doc.uplink_revert_failed(WHY),
}


@pytest.mark.parametrize("code", sorted(PRIOR))
def test_a_note_says_what_the_gateway_said_before(code):
    assert code in CODES
    assert doc.note_line({"code": code, "os": WHY, "names": "client_subnet, link"}) == PRIOR[code]()


def test_a_reason_of_the_system_is_escaped_into_the_line():
    got = doc.note_line({"code": "bot_failed", "os": WHY})
    assert "<b>" not in got and "&lt;b&gt;" in got


def test_settings_that_did_not_apply_are_named_in_words():
    got = doc.note_line({"code": "env_failed", "os": WHY, "names": "client_subnet, admin_ips, link"})
    assert f"({doc.HUMAN['client_subnet']}, {doc.HUMAN['admin_ips']}, {doc.HUMAN['link']})" in got
    assert "client_subnet" not in got and "admin_ips" not in got


def test_a_failed_mail_check_names_the_server_in_markup():
    why = "IMAP imap.example.org:993: вход отклонён"
    got = doc.note_line({"code": "mail_check_failed", "os": why})
    assert doc.mail_why(why) in got and "<code>imap.example.org:993</code>" in got


@pytest.mark.parametrize("note", [{"code": "later_code", "os": WHY}, {"os": WHY}, "mail_ok", None, 3])
def test_an_unknown_note_gives_no_line(note):
    assert doc.note_line(note) == ""
    assert _shown({"sections": ["server"], "notes": [note]}) == doc.head([doc.HUMAN["server"]])


def test_the_whole_event_says_the_head_and_notes_in_their_order():
    notes = [{"code": "mail_check_failed", "os": "SMTP: авторизация отклонена"},
             {"code": "later_code"},
             {"code": "bot_failed", "os": WHY},
             {"code": "uplink_emergency_same"}]
    got = _shown({"sections": ["server", "client_subnet", "mail"], "notes": notes})
    assert got.split("\n") == [
        doc.head([doc.HUMAN["server"], doc.HUMAN["client_subnet"], doc.HUMAN["mail"]]),
        doc.mail_failed(doc.mail_why("SMTP: авторизация отклонена"), doc.MAIL_FIX_TAIL),
        doc.token_failed(WHY),
        doc.emergency(True),
    ]


def test_notes_without_changed_sections_go_without_the_head():
    got = _shown({"sections": [], "notes": [{"code": "uplink_reverted"}]})
    assert got == doc.UPLINK_REVERTED
