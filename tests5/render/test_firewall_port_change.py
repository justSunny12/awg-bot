"""Шаблон исхода смены порта SSH: удача с обоими портами, отказ с причиной и выводом системы.

Цена ошибки: итог смены звучит без портов или словом `None`; отказ без причины; текст системы не экранирован.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import get_args

from awgbot.agent.sshaccess.model import PutHow
from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events, firewall

TZ = timezone(timedelta(hours=3))
KIND = ev.evt_firewall_ssh_port_change


def _shown(variant: str, fields: dict, kind: str = KIND) -> str:
    known = set(catalog()[kind].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(kind, variant, "admin")
    assert tmpl is not None, variant
    return tmpl.marked(fields, TZ)


def test_both_outcomes_have_their_own_words_and_name_the_ports():
    done = _shown("done", {"before": 22, "after": 2222})
    failed = _shown("failed", {"before": 22, "after": 2222, "reason": "check"})
    assert done != failed and "22" in done and "2222" in done
    assert "None" not in done + failed and not done.endswith(".")


def test_every_way_a_port_change_ends_has_words():
    assert set(firewall.PORT_WHY) == set(get_args(PutHow))
    assert len(set(firewall.PORT_WHY.values())) == len(firewall.PORT_WHY)


def test_a_failure_names_its_reason_and_the_escaped_output():
    got = _shown("failed", {"before": 22, "after": 2222, "reason": "interrupted", "os": "<sshd_config> line 3"})
    assert firewall.PORT_WHY["interrupted"] in got and "interrupted" not in got
    assert "&lt;sshd_config&gt;" in got and "<sshd_config>" not in got


def test_the_gateway_outcomes_have_their_own_words_name_the_ports_and_escape_the_output():
    kind = ev.evt_gateway_ssh_port_change
    done = _shown("done", {"before": 22, "after": 2222}, kind)
    failed = _shown("failed", {"before": 22, "after": 2222, "reason": "check", "os": "<sshd_config>"}, kind)
    assert done != failed and "22" in done and "2222" in done
    assert done != _shown("done", {"before": 22, "after": 2222}), "шлюзу — слова сервера"
    assert firewall.PORT_WHY["check"] in failed and "check" not in failed and "&lt;sshd_config&gt;" in failed
    assert "None" not in done + failed and not done.endswith(".")
    assert done == firewall.gateway_port_changed(22, 2222)
    target = done.split()[-1]
    assert target.endswith(":2222") and target != ":2222", "без адреса цель проброса всё равно названа"
    addressed = _shown("done", {"before": 22, "after": 2222, "lan_addr": "192.0.2.10"}, kind)
    assert addressed == firewall.gateway_port_changed(22, 2222, "192.0.2.10")
    assert "<code>192.0.2.10:2222</code>" in addressed and target not in addressed
