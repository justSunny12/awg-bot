"""Договор `gw.channel` как данные: правила операций, постоянные сроков и пределов, порты, хранилище, каталог.

Цена ошибки: экран бота шлюза или пакет перехода не могут прочитать, на связи ли шлюз; операцию отправки слова
можно позвать с провода; ритм переподключения ровный (маячок) или потолок очереди ответов размыт; резервная копия
сервера крупнее предела Bot API уходит в канал.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

import awgbot.proto as proto
from awgbot.agent.access.model import ADMINS, ON_HOST, rule_of
from awgbot.agent.gw.channel import api, model
from awgbot.agent.gw.channel import events as channel_events
from awgbot.agent.gw.channel import needs
from awgbot.proto.ops import kind_of
from tests5.kit.events import CATALOG_PATH


@pytest.mark.parametrize("op", ["state", "server", "relay", "backup_relay"])
def test_the_reads_and_the_relay_are_for_the_admin_from_the_chat_and_the_terminal(op):
    r = rule_of(getattr(api.Api, op))
    assert r is not None and r.roles == ADMINS and r.via == ON_HOST, r


@pytest.mark.parametrize("op", ["traffic", "send", "queue", "queue_drop", "snapshot_put", "retry_note", "retry_due",
                                "hold", "reconnect"])
def test_the_transport_operations_are_in_process_only(op):
    """С сервера и с провода слово в канал не положить: только модули шлюза в своём процессе."""
    r = rule_of(getattr(api.Api, op))
    assert r is not None and not r.roles and not r.anyone, r


def test_the_kinds_of_operations():
    reads = {"state", "server", "relay", "traffic", "retry_due"}
    for op in api.SERVED["gateway"]:
        assert kind_of(getattr(api.Api, op)) == ("read" if op in reads else "act"), op


def test_the_gateway_serves_exactly_thirteen_operations():
    assert api.SERVED == {"gateway": frozenset({"state", "server", "relay", "traffic", "send", "queue", "queue_drop",
                                                "snapshot_put", "retry_note", "retry_due", "backup_relay", "hold",
                                                "reconnect"})}


def test_the_part_port_has_six_methods():
    part = {n for n in vars(needs.Part) if not n.startswith("_")}
    assert part == {"name", "hello", "words", "opened", "closed", "port"}, part


def test_the_reconnect_pauses_grow_to_forty_five_seconds():
    assert model.SESSION_PAUSES_S == (5, 15, 45)
    assert list(model.SESSION_PAUSES_S) == sorted(set(model.SESSION_PAUSES_S)), "паузы обязаны расти"


def test_the_probe_terms():
    assert model.PROBE_QUIET_S == 300
    assert model.PONG_S == 60


def test_the_limits_and_terms():
    assert model.QUEUE_PER_KIND == 8
    assert model.LINK_GONE_S == 600
    assert model.RETRY_AFTER_S == 600
    assert model.RELAY_WAIT_S == 180


def test_the_relay_refusals_and_the_breaks():
    assert set(model.RelayWhy.__args__) == {"big", "empty", "foreign"}, "отказы входа"
    assert set(model.RelayEnd.__args__) == {"cut", "no_answer", "refused"}, "исходы принятой передачи"
    assert model.RELAY == "relay" and model.OFFLINE == "offline"
    assert set(model.Broken.__args__) == {"", "no_space", "read_only", "io", "old_plumbing", "no_helper"}
    assert set(model.Delivery.__args__) == {"own", "peer_svc"}, \
        "просить повтор можно только то, что сервер умеет прислать снова"


def test_the_state_table_is_the_modules_and_stays_on_the_gateway():
    owners = tomllib.loads((Path(proto.__file__).with_name("owners.toml")).read_text(encoding="utf-8"))
    rec = owners["state"]["st_gw_channel"]
    assert rec["owner"] == "agent.gw.channel" and rec["keys"] == ["server", "queue", "retry", "relay"]
    assert rec["backup"] == "out", "состояние канала уехало в копию сервера"
    assert "relay" not in rec["data"], "запись передачи копии будила бы такт монитора"


def test_the_relay_is_a_long_operation_answered_by_its_state():
    """Приём передачи — класс `apply` с ответом состоянием; исход — событием такта, а не ответом вызова."""
    assert api.Api.backup_relay.__op_time__ == "apply"
    assert api.Api.backup_relay.__annotations__["return"] == "Relay"
    assert api.Api.relay.__annotations__["return"] == "Relay | None"
    assert {f for f in model.Relay.__dataclass_fields__} == {"phase", "since"}


def test_the_module_has_one_event_the_relay_outcome_and_no_settings():
    """Единственное событие канала — исход передачи копии: администратору, правкой сообщения «передаю»."""
    cat = tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    own = {k: v for k, v in cat.items() if isinstance(v, dict) and v.get("owner") == "agent.gw.channel"}
    assert list(own) == ["evt_gateway_copy_relay"], list(own)
    rec = own["evt_gateway_copy_relay"]
    assert rec["variants"] == ["done", "failed"] and rec["audience"] == ["admin"]
    assert rec["live"] == "relay" and rec["live_end"] is True and rec["side"] == "gateway"
    assert set(rec["fields"]) == {"reason", "code", "k", "n"}
    assert channel_events.EMITS == ("evt_gateway_copy_relay",)
    assert model.SETTINGS == ()
