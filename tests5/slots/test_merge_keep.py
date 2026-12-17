"""Копия настроек шлюза из восстанавливаемой копии сервера (`slots/_merge.py::copied`): блок прежней формы — настройки
и ящик с паролем рядом с SSH-доступом (копии 4.2 и сервера до 5.0.0) — ложится только SSH-доступом.

Цена ошибки: пароль ящика шлюза лежит в базе восстановленного сервера и уезжает в его следующие резервные копии, пока
шлюз не выйдет на связь, — а у снятого с эксплуатации шлюза навсегда.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.slots._merge import copied
from awgbot.agent.wire.gwchan import keep

PASSWORD = "DUMMY-old-keep-password"
OLD = {"v": 1, "hash": "0123456789abcdef", "at": "2026-01-10T03:00:00+03:00", "asked": "device",
       "items": {"conf": {"quiet_hours.quiet_hours_enabled": True}, "fw": {"SSH_FILTER": "1"},
                 "mail": {"login": "box@example.org", "password": PASSWORD, "imap_host": "imap.example.org",
                          "smtp_host": "smtp.example.org"}},
       "traffic": {"month": "2026-01", "rx": 1, "tx": 2}}


def test_a_block_of_the_old_form_keeps_only_the_ssh_access_with_its_print():
    got = json.loads(copied(json.dumps(OLD)))
    assert got["items"] == {"fw": {"SSH_FILTER": "1"}}
    assert got["hash"] == keep.print_(keep.Items(fw={"SSH_FILTER": "1"})), "отпечаток не по тому, что осталось"
    assert got["traffic"] == OLD["traffic"] and got["at"] == OLD["at"]
    assert PASSWORD not in copied(json.dumps(OLD))


@pytest.mark.parametrize("extra", [{}, {"asked": "device"}])
def test_a_block_of_the_new_form_is_kept_byte_for_byte(extra):
    """Ключи прежних форм внутри блока (`asked`) никто не читает — копия ложится как есть."""
    new = json.dumps({**{k: v for k, v in OLD.items() if k != "asked"}, "items": {"fw": {"SSH_FILTER": "1"}},
                      **extra})
    assert copied(new) == new


def test_not_an_object_is_no_block():
    assert copied("[1]") == "" and copied("x") == "" and copied(None) == ""
