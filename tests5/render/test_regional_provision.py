"""Шаблон исхода развёртывания обвязки РФ-доступа: удача и отказ с кодами причины, шага и следствия.

Цена ошибки: отказ без шага и причины звучит пустыми скобками кода или словом `None`; совет о повторе звучит и
тогда, когда отказ не от скрипта; текст системы не экранирован.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events, regional

TZ = timezone(timedelta(hours=3))
KIND = ev.evt_regionalRouting_provision


def _shown(variant: str, fields: dict) -> str:
    known = set(catalog()[KIND].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(KIND, variant, "admin")
    assert tmpl is not None, variant
    return tmpl.marked(fields, TZ)


def test_both_outcomes_have_their_own_words():
    done, failed = _shown("done", {}), _shown("failed", {"reason": "script"})
    assert done and failed and done != failed
    assert "<code>" not in done


def test_a_failure_names_reason_step_and_cause_in_order():
    got = _shown("failed", {"reason": "script", "step": "apt", "cause": "pkg_install"})
    assert "<code>script</code> · <code>apt</code> · <code>pkg_install</code>" in got
    assert regional.PROVISION_TAIL in got and not got.endswith(".")


def test_a_failure_without_step_and_cause_names_only_the_reason():
    got = _shown("failed", {"reason": "interrupted"})
    assert "<code>interrupted</code>" in got
    assert "<code></code>" not in got and "None" not in got and " · " not in got
    assert regional.PROVISION_TAIL not in got, "совет о повторе скрипта — при отказе не скрипта"
    assert not got.endswith("\n")


def test_a_failure_with_the_cause_but_no_step_keeps_the_cause():
    got = _shown("failed", {"reason": "interrupted", "cause": "no_dnsmasq"})
    assert "<code>interrupted</code> · <code>no_dnsmasq</code>" in got


def test_the_system_text_is_its_own_escaped_line():
    got = _shown("failed", {"reason": "base_link", "os": "DUMMY <x> & y"})
    assert "<code>DUMMY &lt;x&gt; &amp; y</code>" in got.split("\n")
    assert "<x>" not in got


def test_the_package_hint_is_only_for_the_package_step():
    apt = _shown("failed", {"reason": "script", "step": "apt", "cause": "pkg_install"})
    host = _shown("failed", {"reason": "script", "step": "host", "cause": "exit"})
    assert regional.PROVISION_APT in apt
    assert regional.PROVISION_APT not in host and regional.PROVISION_TAIL in host
