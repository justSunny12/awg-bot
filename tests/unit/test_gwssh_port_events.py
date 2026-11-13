"""Порт sshd шлюза сменился — событие очереди (domain/gwssh.py, реконсайл SSH): вариант по
тому, перевыставилась ли таблица, владелец конфига — кодом, порты — числами; такт монитора
шлюза событие выпускает, а прежним путём ничего не отдаёт.

Цена ошибки: владелец, названный не тем кодом, — шаблон говорит «задал OMV», когда порт
правили мимо бота (и человек ищет не там); владелец, названный, когда его не узнали, —
ложная подсказка; слово о смене порта, оставшееся прежним уведомлением рядом с событием, —
два сообщения о том же; слова шаблона не те, что говорило место, — вычитка видела другие.
"""
from __future__ import annotations

from datetime import timezone

import pytest

from awgbot.infra import gwguard, sshd
from awgbot.proto import events as ev
from awgbot.render import events as render
from awgbot.render import firewall as fw_words
from tests import eventkit
from tests.unit.test_gateway_ssh import host, svc
from tests.unit.test_gw_monitor_events import _status as quiet_status

__all__ = ["host", "svc"]

pytestmark = pytest.mark.unit


def _no_owner():
    raise sshd.SshdError("DUMMY")


@pytest.mark.parametrize("owner, code", [
    (sshd.SshdOwner("omv", "DUMMY-where", 2222), fw_words.GW_OWNER_OMV),
    (sshd.SshdOwner("generator", "", None, "DUMMY-managed"), fw_words.GW_OWNER_OTHER),
    (sshd.SshdOwner(), fw_words.GW_OWNER_MANUAL),
    (None, None),
], ids=["omv", "other", "manual", "unknown"])
@pytest.mark.parametrize("ok", [True, False], ids=["reasserted", "reassert_failed"])
def test_the_port_event_names_the_owner_by_code_and_says_the_words_of_the_place(svc, host, monkeypatch, owner,
                                                                              code, ok):
    gwguard.write_env(SSH_PORT="22")
    host.listening = [2222]
    if owner is None:
        monkeypatch.setattr(sshd, "owner", _no_owner)
    else:
        host.owner = owner
    if not ok:
        monkeypatch.setattr(gwguard, "reassert", lambda: (False, "DUMMY"))
    assert svc.ssh_reconcile(host.info()) == []
    (note,) = eventkit.queued(svc)
    assert note.kind == ev.evt_firewall_ssh_port_followed
    assert note.variant == ("gateway" if ok else "reassert_failed")
    assert note.fields == {"before": 22, "after": 2222} | ({} if code is None else {"owner": code})
    shown = render.find(note.kind, note.variant, "admin").marked(note.fields, timezone.utc)
    assert shown == fw_words.gateway_port_followed("22", 2222, fw_words.gateway_who(code), ok)


def test_the_monitor_tick_issues_the_port_event_and_hands_nothing_to_the_former_path(svc, host, monkeypatch):
    """Реконсайл SSH идёт внутри снимка такта: событие — в очереди, ответ такта пуст."""
    gwguard.write_env(SSH_PORT="22")
    host.listening = [2222]
    host.owner = sshd.SshdOwner("omv", "DUMMY-where", 2222)
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: [])
    monkeypatch.setattr(svc, "tg_mark_ensure", lambda missing=None: 0)

    def status():
        svc.ssh_reconcile(host.info())                    # как его зовёт снимок такта
        return quiet_status()
    monkeypatch.setattr(svc, "status", status)
    assert svc.monitor_tick() == []
    assert svc.monitor_tick() == []
    assert eventkit.said_names(svc) == ["evt_firewall_ssh_port_followed.gateway"]
