"""Шаблоны событий шлюза о документе конфигурации и аплинке (`render/gateway/doc`),
замечаний при запуске (`render/remarks`) и первого устройства администратора
(`render/device`).

Что стережём: прежние функции текста и строки на местах выпуска дают ровно то, что
шаблон тройки на тех же полях: итог документа — заголовок с применёнными разделами и
строки частей по порядку; отказ нового конфига аплинка, откат прерванной транзакции и
применение без подтверждения — каждое своим событием; замечания — пунктами, готовая
разметка не экранируется второй раз; конфиг VPN событием не едет.
Цена ошибки: после переключения мест выпуска на события администратор получает другие
слова, чем сегодня, или секрет оказывается в поле события.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.gw.cfg import _apply, _uplinkback
from awgbot.bot.texts.admin import create
from awgbot.domain.notices import gateway as ng
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.render import events as rev
from awgbot.render import remarks
from awgbot.render.gateway import doc
from awgbot.runtime import preflight
from awgbot.util import timeutil
from awgbot.util.textfmt.base import Markup

pytestmark = pytest.mark.unit


def _sample(kind: str, variant: str = "") -> dict:
    return events_load.catalog()[kind].sample(variant)


def _marked(kind: str, variant: str = "", fields: dict | None = None) -> str:
    tpl = rev.find(kind, variant, "admin")
    assert tpl is not None, f"нет шаблона {kind}.{variant}"
    return tpl.marked(_sample(kind, variant) if fields is None else fields, timeutil.TZ)


# ── документ конфигурации ────────────────────────────────────────────────────

def _host() -> SimpleNamespace:
    return SimpleNamespace(mail_why=ng.mail_why, mail_fix_tail=lambda: ng.MAIL_FIX_TAIL)


@pytest.mark.parametrize("sections", [[], ["server"], ["env", "mail", "token", "reserve", "quorum", "uplink"]])
def test_the_applied_document_is_one_message_of_its_parts(sections):
    c = SimpleNamespace(p=SimpleNamespace(host=_host()))
    notes = (_apply.mail_lines(c, {"state": "ok"}) + _apply.mail_lines(c, {"state": "fail", "why": "IMAP h:1: <x>"})
             + [doc.token_failed("a <b>"), doc.env_failed(["env"], "e & f"), _uplinkback.emergency_note(True),
                doc.RESERVE_UP, doc.QUORUM_OFF])
    want = "\n".join(([doc.head(sections)] if sections else []) + notes)
    assert _marked(ev.evt_gateway_cfg_applied, fields={"sections": sections, "notes": notes}) == want
    assert _apply.names(sections) == doc.names(sections)


def test_the_rejected_document_is_its_own_event():
    f = {"reason": "a <b> & c"}
    assert _marked(ev.evt_gateway_cfg_rejected, fields=f) == doc.rejected(f["reason"])
    record = events_load.catalog()[ev.evt_gateway_cfg_rejected]
    assert record.side == events_load.catalog()[ev.evt_gateway_cfg_applied].side == "gateway"


def test_the_mail_reason_is_one_object_on_both_paths():
    assert ng.mail_why is doc.mail_why and ng.MAIL_FIX_TAIL == doc.MAIL_FIX_TAIL


# ── аплинк вне документа ─────────────────────────────────────────────────────

@pytest.mark.parametrize("res, variant, fields", [
    ({"state": "reverted"}, "reverted", {}),
    ({"state": "revert_failed", "error": "e <1>", "back_why": "b & 2"}, "revert_failed",
     {"reason": "e <1>", "back_why": "b & 2"}),
    ({"state": "revert_failed", "error": "e <1>"}, "revert_failed", {"reason": "e <1>"}),
    ({"state": "revert_failed"}, "revert_failed", {}),
    ({"state": "failed", "error": "x & y"}, "refused", {"reason": "x & y"}),
    ({"state": "failed"}, "refused", {}),
])
def test_uplink_refusals_are_the_same_as_before(res, variant, fields):
    assert _marked(ev.evt_gateway_uplink_apply_failed, variant, fields) == _uplinkback.fail_note(res)


@pytest.mark.parametrize("same", [True, False])
def test_the_emergency_apply_is_its_own_event(same):
    assert _marked(ev.evt_gateway_uplink_emergency_applied, fields={"same_device": same}) == \
        _uplinkback.emergency_note(same)


@pytest.mark.parametrize("pending", [True, False])
@pytest.mark.parametrize("ok", [True, False])
def test_the_rollback_after_a_restart_is_the_same_as_before(pending, ok):
    c = SimpleNamespace(
        p=SimpleNamespace(svc=SimpleNamespace(uplink_paths=lambda: ("DUMMY-next", "DUMMY-txn"), uplink_if=lambda: ""),
                          host=SimpleNamespace(exists=lambda path: True,
                                               read_dict=lambda path: {"iface": "x", "pending": pending})),
        uplink=SimpleNamespace(back=lambda iface, txn: "ok" if ok else "failed", back_why=""))
    kind = ev.evt_gateway_uplink_rolled_back if ok else ev.evt_gateway_uplink_rollback_failed
    assert _marked(kind, "deferred" if pending else "interrupted", {}) == _uplinkback.recover_locked(c)


# ── замечания при запуске ────────────────────────────────────────────────────

def test_startup_remarks_are_the_same_as_before():
    warns = [remarks.awg_silent("awg<0>"), remarks.ssh_unresolved(["a&b.example.org"]),
             Markup('<a href="https://t.me/example_bot?start=gw-1">G</a> &amp;'), remarks.CONF_MISSING]
    lines = [w if isinstance(w, Markup) else remarks.remark_line(w) for w in warns]
    assert _marked(ev.evt_health_startup_remarks, fields={"remarks": lines}) == preflight.format_warnings(warns)
    assert events_load.catalog()[ev.evt_health_startup_remarks].resolved().fields["remarks"] == "list<marked>"


# ── первое устройство администратора ─────────────────────────────────────────

@pytest.mark.parametrize("address", ["192.0.2.10", "<x>&\"y\""])
def test_admin_bootstrap_carries_the_words_but_not_the_config(address):
    assert _marked(ev.evt_device_admin_bootstrap, fields={"address": address}) == create.admin_bootstrap_device(address)
    assert set(events_load.catalog()[ev.evt_device_admin_bootstrap].resolved().fields) == {"address"}


# ── снятые имена ─────────────────────────────────────────────────────────────

def test_lost_rows_are_part_of_the_restore_report_not_an_event():
    catalog = events_load.catalog()
    assert "evt_backup_restore_rows_lost" not in catalog and ev.evt_backup_restore_done in catalog
