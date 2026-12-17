"""Договор `gw.rekey` как данные: правила операций, порт сопряжения, сроки, события каталога, запись реестра.

Цена ошибки: чтение перехода закрыто терминалу шлюза с неработающим ботом — администратор не видит, что шлюз ждёт решения;
`step` открыт с провода — чужой клиент гоняет переключение линка; срок «назад на прежние», укороченный «для
скорости», — откат живого линка на медленной сети; закрытый ключ перехода без пометки секрета — в журнале.
"""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import get_args

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.gw.rekey import needs as rekey_needs
from awgbot.agent.gw.rekey import model as rekey_model
from awgbot.agent.wire.gwchan import kinds, reasons
from awgbot.proto.ops import ops_of
from tests5.kit.events import shipped
from tests5.kit.neighbour import methods_of
from tests5.net._rules import Want, problems

from ._make import EVENTS

ROOT = Path(__file__).resolve().parents[3]
WANT = {"state": Want("read", ADMINS, ON_HOST), "busy": Want("read"), "step": Want("act")}


def test_three_operations_with_the_rules_named_by_the_contract():
    assert problems("gwrekey", rekey_api.Api, WANT) == []


def test_only_the_gateway_serves_the_module():
    assert rekey_api.SERVED == {"gateway": frozenset(WANT)}


def test_the_step_goes_to_the_host_and_the_reads_are_instant():
    ops = ops_of(rekey_api.Api, "gw.rekey")
    assert getattr(ops["step"], "__op_time__", "") == "script"
    assert getattr(ops["state"], "__op_time__", "") != "script" and getattr(ops["busy"], "__op_time__", "") != "script"


def test_the_join_side_port_has_two_methods_open_and_fixed():
    assert set(methods_of(rekey_needs.JoinSide)) == {"open", "fixed"}


def test_terms_are_the_contract_ones():
    m = rekey_model
    assert (m.SWITCH_S, m.SEARCH_S, m.SEARCH_STEP_S, m.TICK_S, m.SETTINGS) == (90, 24 * 3600, (180, 1800), 10, ())
    assert set(get_args(m.Phase)) == {"ready", "switched", "back", "declined"}
    assert set(get_args(m.Auto)) == {"", "i1", "join"}


def test_the_day_terms_and_the_reading_step_are_those_of_4_2():
    """Принятые ключи без `link_go`, метка отказа — сутки; замер рукопожатия в поиске — раз в 30 с, «мёртв» — два
    замера подряд (как в 4.2.0): короче — отказ забывается до того, как сервер повторит номер; чаще — один всплеск
    потерь переставляет живой линк."""
    m = rekey_model
    assert (m.READY_KEEP_S, m.DECLINED_KEEP_S, m.DEAD_STEP_S) == (24 * 3600, 24 * 3600, 30)
    assert not hasattr(m, "FIXED_KEEP_S"), "у факта фиксации сопряжения снова свой срок по часам"


def test_the_module_owns_two_outcome_events_and_no_invitation_message():
    """Итоги смены — «не поднялись» и «на новых ключах»; сообщения приглашения больше нет (человека не спрашивают),
    править нечего: ключа обновляемого сообщения у итогов нет. О замене, отзыве и сроке приглашения шлюз молчит."""
    cat = shipped()
    own = sorted(n for n in cat.names() if cat.owner(n) == "agent.gw.rekey")
    assert own == sorted(EVENTS)
    raw = tomllib.loads((ROOT / "awgbot" / "proto" / "events.toml").read_text(encoding="utf-8"))
    for name in EVENTS:
        assert raw[name]["side"] == "gateway" and "live" not in raw[name] and "live_end" not in raw[name], name
    assert not {"evt_gateway_link_keys_superseded", "evt_gateway_link_keys_withdrawn"} & set(cat.names())


def test_the_state_record_keeps_both_configs_as_secrets_out_of_backups():
    rec = tomllib.loads((ROOT / "awgbot" / "proto" / "owners.toml").read_text(encoding="utf-8"))["state"]["st_gw_rekey"]
    assert rec["owner"] == "agent.gw.rekey"
    assert set(rec["keys"]) == {"state", "next", "prev"} and set(rec["secret"]) == {"next", "prev"}
    assert rec["backup"] == "out"


def test_the_wire_words_of_the_change_and_their_codes():
    assert {k for k, w in kinds.WORDS.items() if w.family == "rekey"} == {
        "link_next", "link_go", "link_cancel", "link_ack", "link_done"}
    assert "join" in kinds.WORDS["link_next"].phase and "join" in kinds.WORDS["link_ack"].phase
    assert kinds.REKEY_ACK == ("asked", "ready", "declined") and kinds.REKEY_KEYS == ("new", "old")
    assert kinds.REKEY_AUTO == ("i1", "join")
    assert set(reasons.CODES["rekey"]) == {"busy", "conf", "link_down", "declined", "host", "unknown"}
