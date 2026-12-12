"""Договор `gw.upd` как данные: одна операция чтения, сроки ожиданий, перечни состояний и причин провода, события.

Цена ошибки: состояние команды закрыто терминалу шлюза с неработающим ботом — администратор не видит, почему шлюз не обновился;
перечень `upd_ack.state` шлюза разошёлся со словарём — набор сервера пропускает ответ и ждёт до срока; код
«нужен сервер новее» вернулся — шлюз отказывает выпуску своей линии.
"""
from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path
from typing import get_args

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.gw.upd import api as upd_api
from awgbot.agent.gw.upd import model as upd_model
from awgbot.agent.updates import model as updates_model
from awgbot.agent.wire.gwchan import kinds, reasons
from tests5.kit.events import shipped
from tests5.net._rules import Want, problems

from ._make import FAILED, REVERTED

ROOT = Path(__file__).resolve().parents[3]


def test_one_read_open_to_the_admin_on_the_host():
    assert problems("gwupd", upd_api.Api, {"state": Want("read", ADMINS, ON_HOST)}) == []
    assert upd_api.SERVED == {"gateway": frozenset({"state"})}


def test_terms_of_the_waits_are_the_contract_ones():
    m = upd_model
    assert (m.START_DELAY_S, m.SETTINGS) == ((20, 120), ())
    assert (upd_model.BUSY_POLL_S, updates_model.BUSY_WAIT_S) == (15, 600), "срок ожидания занятости — общий для ролей"


def test_the_ack_states_are_the_states_of_the_wire_dictionary():
    assert tuple(get_args(upd_model.AckState)) == kinds.UPD_STATE
    assert set(get_args(upd_model.AckState)) <= set(get_args(upd_model.State))
    assert set(get_args(upd_model.Cause)) == {"fleet", "retry", "final"}
    assert kinds.UPD_WHY == ("fleet", "catchup")


def test_only_forward_and_one_line_codes_and_no_newer_server_condition():
    codes = set(reasons.CODES["upd"])
    assert {"busy", "older", "line", "not_applied", "revert", "silent", "version", "unknown"} <= codes
    assert not {"below_floor", "needs_main", "requires"} & codes, "условия «нужен сервер новее» в 5.x нет"
    assert {"busy", "rekey", "host", "generation"} <= codes


def test_the_fields_of_the_command_read():
    assert [f.name for f in dataclasses.fields(upd_model.Upd)] == [
        "state", "target", "prev", "why", "need", "generation", "release_generation", "cause", "tries", "detail"]
    got = upd_model.Upd(state="idle", target="", prev="")
    assert (got.generation, got.release_generation) == (0, 0)


def test_the_module_owns_the_failure_and_the_revert_events_and_not_the_update_one():
    cat = shipped()
    assert sorted(n for n in cat.names() if cat.owner(n) == "agent.gw.upd") == sorted([FAILED, REVERTED])
    assert cat.variants(FAILED) == ("fleet", "retry", "final")
    assert cat.owner("evt_gateway_updated") != "agent.gw.upd", "«обновился» выпускает шаг старта updates"


def test_the_command_record_is_local_and_out_of_backups():
    rec = tomllib.loads((ROOT / "awgbot" / "proto" / "owners.toml").read_text(encoding="utf-8"))["state"]["st_gw_upd"]
    assert rec["owner"] == "agent.gw.upd" and rec["keys"] == ["cmd"]
    assert rec["backup"] == "out"


def test_the_wire_words_of_the_command():
    assert {k for k, w in kinds.WORDS.items() if w.family == "upd"} == {"upd", "upd_commit", "upd_revert", "upd_ack"}
    assert kinds.WORDS["upd_ack"].side == "gateway"
