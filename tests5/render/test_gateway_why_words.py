"""Причина отказа шлюза словами по коду (`render/gateway/why.py`) и её показ: уведомление сервера о расхождении,
смена ключей линка, токен бота шлюза; у бота шлюза — документ не прошёл проверку, отказ аплинка вне документа.

Цена ошибки: администратор видит код провода вместо причины («не применил: link_down», «не прошла проверку:
peer_net_overlap»); новый код шлюза без слов молча доходит до человека кодом; чужой ключ из ответа шлюза ломает
разметку; текст системы теряется или идёт без обрезки.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import get_args

import pytest

from awgbot.agent.gw.cfg.reply import applied_why
from awgbot.agent.gw.host.model import Applied, ApplyWhy
from awgbot.agent.gw.host.txn.uplink import FOREIGN, JOURNAL_WRITE
from awgbot.agent.wire.gwchan.reasons import CODES, parse_reason
from awgbot.proto import events as ev
from awgbot.render import events
from awgbot.render.gateway import doc, why
from awgbot.render.gateway.doc import unreverted_left
from awgbot.render.words import OS_SHOWN

TZ = timezone(timedelta(hours=3))
SLOT = {"id": 3, "name": "Дача"}
OS = "DUMMY: ошибка <b>системы</b>"
CFG = [c for c in CODES["cfg"] if c != "unknown"]
REKEY = [c for c in CODES["rekey"] if c not in ("unknown", "declined")]
INNER = [k for k in get_args(ApplyWhy) if k not in ("", "unknown")]
LAN_MODE = {"kind": "env", "key": "lan_mode", "mine": "1", "theirs": "0"}


def _shown(kind: str, variant: str, fields: dict[str, object]) -> str:
    tmpl = events.find(kind, variant, "admin")
    assert tmpl is not None
    return tmpl.marked(fields, TZ)


def _drift(**fields: object) -> list[str]:
    return _shown(ev.evt_gateway_config_drift, "", {"slot": SLOT, "items": [LAN_MODE], **fields}).split("\n")


# ── таблица слов ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", CFG)
def test_every_cfg_code_has_words_without_the_code(code):
    for key in ("", "DUMMY"):
        got = why.cfg_why(code, key, 30)
        assert got and code not in got, f"код {code} без слов"


def test_the_cfg_codes_say_different_things():
    said = [why.cfg_why(c) for c in CFG]
    assert len(set(said)) == len(said)


@pytest.mark.parametrize("inner", INNER)
def test_every_inner_apply_code_is_refined_under_the_code_the_gateway_sends(inner):
    """Внутренний код применения шлюза приходит частью `k` причины под кодом провода — уточнение обязано ждать
    именно этот код, иначе слова молча общие."""
    sent = applied_why(Applied(state="failed", changed=(), how=None, why=inner))
    assert (sent.c, sent.k) == (why.APPLY[inner][0], inner)
    got = why.cfg_why(sent.c, sent.k, sent.n)
    assert got and inner not in got and sent.c not in got


@pytest.mark.parametrize("code", REKEY)
def test_every_rekey_code_has_words(code):
    got = why.rekey_why(code)
    assert got and code not in got


def test_the_rekey_codes_say_different_things():
    assert len({why.rekey_why(c) for c in REKEY}) == len(REKEY)


def test_the_inner_code_is_stronger_than_the_wire_code():
    assert why.cfg_why("link_down", "no_handshake", 90) != why.cfg_why("link_down")
    assert "90" in why.cfg_why("link_down", "no_handshake", 90)
    assert why.cfg_why("link_down", "no_handshake") != why.cfg_why("link_down", "no_handshake", 90)
    assert why.cfg_why("unit", "unit_write") != why.cfg_why("unit")


def test_the_inner_code_counts_only_under_its_own_wire_code():
    """`k` у других кодов несёт другое: код обвязки аплинка, отказ службы хоста, ключ проверки."""
    assert why.cfg_why("uplink_down", "no_handshake", 60) == why.cfg_why("uplink_down", "", 60)
    assert why.cfg_why("host", "busy") == why.cfg_why("host")


def test_a_retrying_unit_is_said_apart_from_a_first_run():
    """Обвязка повторяет прогон после отказа — свои слова, не «ещё запускается»: рядом с тревогой о неудавшемся
    прогоне это читалось бы противоречием; код провода тот же `busy`, что у первого прогона."""
    said = why.cfg_why("busy", "retrying")
    assert why.APPLY["retrying"][0] == why.APPLY["activating"][0] == "busy"
    assert said and "retrying" not in said
    assert said not in (why.cfg_why("busy", "activating"), why.cfg_why("busy"), why.cfg_why("busy", "still_applying"))


def test_data_of_the_key_is_escaped_inside_the_words():
    for code in ("peer_net_overlap", "missing_key", "port", "uplink_key"):
        got = why.cfg_why(code, "<b>x</b>")
        assert "<b>" not in got and "&lt;b&gt;x&lt;/b&gt;" in got
    assert why.cfg_why("peer_net_overlap", "198.51.100.0/24") != why.cfg_why("peer_net_overlap")


@pytest.mark.parametrize("code", ["unknown", "later_code", ""])
def test_an_unknown_code_has_no_words(code):
    assert why.cfg_why(code) == "" and why.rekey_why(code) == ""


def test_the_uplink_words_by_the_code_of_the_unit():
    said = {c: why.uplink_why(c) for c in why.UPLINK}
    assert all(w and c not in w for c, w in said.items())
    assert why.uplink_why("later_code") == why.UPLINK_OTHER and why.UPLINK_OTHER not in said.values()
    assert why.uplink_why("") == ""


def test_a_foreign_tunnel_is_said_in_words_in_the_event_and_on_the_slot_card():
    """Отказ `uplink_foreign` ставит агент шлюза, не скрипт: и событие шлюза, и карточка слота сервера (код `host`,
    уточнение в `k`) говорят о постороннем туннеле, а не общее «скрипт отказал» / «служба хоста отказала»."""
    assert why.uplink_why(FOREIGN) == why.FOREIGN != why.UPLINK_OTHER
    assert why.cfg_why("host", FOREIGN) == why.FOREIGN != why.cfg_why("host")
    assert FOREIGN not in why.FOREIGN


def test_an_unnamed_uplink_is_said_in_words_on_the_slot_card_too():
    """`uplink_unnamed` — тоже отказ агента, а не службы хоста: карточка говорит его словами."""
    assert why.cfg_why("host", "uplink_unnamed") == why.uplink_why("uplink_unnamed") == why.UNNAMED != why.HOST


def test_an_unwritten_uplink_journal_is_said_as_not_written_not_as_a_script_refusal():
    """Журнал транзакции аплинка не записан в базу агента — скрипт не запускался."""
    assert why.uplink_why(JOURNAL_WRITE) == why.uplink_why("conf_rejected") != why.UPLINK_OTHER


# ── сервер: расхождение ──────────────────────────────────────────────────────

def test_the_drift_names_the_reason_in_words_and_the_system_text_below():
    lines = _drift(reason="unit", key="reassert", os=OS)
    assert lines[1].endswith(why.cfg_why("unit", "reassert") + "."), "середина уведомления без точки"
    assert lines[2].startswith("<code>") and "&lt;b&gt;" in lines[2] and "<b>" not in lines[2]
    assert len(lines) == 4 and not lines[-1].endswith(".")
    assert "unit" not in "\n".join(lines) and "reassert" not in "\n".join(lines)


def test_the_system_text_is_cut():
    lines = _drift(reason="unit", os="x" * (OS_SHOWN * 2))
    assert lines[2] == "<code>" + "x" * (OS_SHOWN - 1) + "…</code>"


@pytest.mark.parametrize("code", ["unknown", "later_code"])
def test_a_code_without_words_does_not_reach_the_screen(code):
    lines = _drift(reason=code)
    assert code not in "\n".join(lines)
    assert lines == _drift(reason="unknown")
    assert len(lines) == len(_drift()) + 1, "отказ без слов не сказан общей фразой"


def test_a_code_newer_than_this_release_comes_as_unknown_with_the_code_in_the_system_text():
    """С провода незнакомый код приходит кодом `unknown`, присланное — в тексте системы (`parse_reason`): слов нет —
    общая фраза, а присланное видно только моноширинной строкой системы, не словами причины."""
    got = parse_reason("cfg", {"c": "later_code", "d": "DUMMY <b>"})
    lines = _drift(reason=got.c, os=got.d)
    assert lines[:2] == _drift(reason="unknown")[:2]
    assert lines[2] == "<code>later_code DUMMY &lt;b&gt;</code>"
    rk = parse_reason("rekey", {"c": "later_code"})
    shown = _shown(ev.evt_gateway_rekey_failed, "refused", {"slot": SLOT, "reason": rk.c, "os": rk.d}).split("\n")
    assert shown[0] == _shown(ev.evt_gateway_rekey_failed, "refused", {"slot": SLOT, "reason": "unknown"})
    assert shown[1] == "<code>later_code</code>"


def test_the_last_line_has_no_period():
    lines = _shown(ev.evt_gateway_config_drift, "",
                   {"slot": SLOT, "items": [{"kind": "contract", "mine": "", "theirs": ""}], "reason": "write"})
    assert lines.split("\n")[-1].endswith(why.cfg_why("write"))


def test_the_unreverted_line_follows_the_reason():
    items = [{"kind": "env_unreverted", "mine": "", "theirs": ""}, LAN_MODE]
    lines = _shown(ev.evt_gateway_config_drift, "",
                   {"slot": SLOT, "items": items, "reason": "link_down", "key": "no_handshake", "n": 90,
                    "os": OS}).split("\n")
    assert why.cfg_why("link_down", "no_handshake", 90) in lines[1]
    assert lines[2].startswith("<code>")
    assert unreverted_left(["env"]) in lines[3] and lines[3].endswith(".")
    assert len(lines) == 5


def test_an_unreverted_drift_without_words_keeps_its_line():
    items = [{"kind": "link_unreverted", "mine": "", "theirs": ""}]
    base = _shown(ev.evt_gateway_config_drift, "", {"slot": SLOT, "items": items})
    got = _shown(ev.evt_gateway_config_drift, "", {"slot": SLOT, "items": items, "reason": "unknown", "os": OS})
    lines = got.split("\n")
    assert lines[0] == base.split("\n")[0] and lines[1] == base.split("\n")[1] + ".", "середина уведомления без точки"
    assert len(lines) == 3 and lines[2].startswith("<code>")


# ── сервер: смена ключей и токен ─────────────────────────────────────────────

@pytest.mark.parametrize("variant", ["not_raised", "refused"])
@pytest.mark.parametrize("code", REKEY)
def test_a_rekey_failure_is_said_in_words(variant, code):
    lines = _shown(ev.evt_gateway_rekey_failed, variant, {"slot": SLOT, "reason": code, "os": OS}).split("\n")
    assert why.rekey_why(code) in lines[0] and code not in "\n".join(lines)
    assert len(lines) == 2 and lines[1].startswith("<code>")


@pytest.mark.parametrize("variant", ["not_raised", "refused"])
def test_a_rekey_failure_without_words_shows_no_code(variant):
    got = _shown(ev.evt_gateway_rekey_failed, variant, {"slot": SLOT, "reason": "later_code"})
    assert "later_code" not in got and got == _shown(ev.evt_gateway_rekey_failed, variant,
                                                     {"slot": SLOT, "reason": "unknown"})


def test_a_token_failure_names_any_reason_and_the_system_text():
    lines = _shown(ev.evt_gateway_token_apply_failed, "", {"slot": SLOT, "reason": "host", "os": OS}).split("\n")
    assert lines[0].endswith(why.cfg_why("host")) and lines[1].startswith("<code>")


# ── бот шлюза ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", CFG)
def test_a_rejected_document_says_the_check_in_words(code):
    got = _shown(ev.evt_gateway_cfg_rejected, "", {"reason": code, "section": "env", "key": "198.51.100.0/24"})
    assert why.cfg_why(code, "198.51.100.0/24") in got and code not in got


def test_a_rejected_document_without_words_shows_no_code():
    got = _shown(ev.evt_gateway_cfg_rejected, "", {"reason": "later_code", "section": "env"})
    assert "later_code" not in got and got == doc.rejected("")


def test_a_refused_uplink_says_the_unit_reason_in_words():
    lines = _shown(ev.evt_gateway_uplink_apply_failed, "refused", {"reason": "uplink_unnamed", "os": OS}).split("\n")
    assert lines[0].endswith(why.uplink_why("uplink_unnamed")) and "uplink_unnamed" not in "\n".join(lines)
    assert len(lines) == 2 and "&lt;b&gt;" in lines[1]


def test_an_unreverted_uplink_says_why_the_old_one_did_not_return():
    lines = _shown(ev.evt_gateway_uplink_apply_failed, "revert_failed",
                   {"reason": "no_handshake", "os": "DUMMY up", "back_why": "uplink_write",
                    "back_os": "DUMMY back"}).split("\n")
    assert why.uplink_why("uplink_write") in lines[0] and "uplink_write" not in lines[0]
    assert lines[1:] == ["<code>DUMMY up</code>", "<code>DUMMY back</code>"]


def test_an_unreverted_uplink_without_the_back_reason_says_why_the_new_one_failed():
    lines = _shown(ev.evt_gateway_uplink_apply_failed, "revert_failed", {"reason": "no_handshake"}).split("\n")
    assert len(lines) == 1 and why.uplink_why("no_handshake") in lines[0] and "no_handshake" not in lines[0]


def test_an_uplink_failure_without_a_code_is_a_bare_head():
    got = _shown(ev.evt_gateway_uplink_apply_failed, "refused", {})
    assert "\n" not in got and not got.endswith(":") and got in doc.uplink_refused("")
