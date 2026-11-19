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
from awgbot.agent.wire.gwchan import relay
from awgbot.proto.ops import kind_of
from tests5.kit.events import CATALOG_PATH


@pytest.mark.parametrize("op", ["state", "server", "backup_relay"])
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
    reads = {"state", "server", "traffic", "retry_due"}
    for op in api.SERVED["gateway"]:
        assert kind_of(getattr(api.Api, op)) == ("read" if op in reads else "act"), op


def test_the_gateway_serves_exactly_twelve_operations():
    assert api.SERVED == {"gateway": frozenset({"state", "server", "traffic", "send", "queue", "queue_drop",
                                                "snapshot_put", "retry_note", "retry_due", "backup_relay", "hold",
                                                "reconnect"})}


def test_the_part_port_has_seven_methods_and_the_foreign_port_one():
    part = {n for n in vars(api.Part) if not n.startswith("_")}
    assert part == {"name", "hello", "words", "urgent", "opened", "closed", "port"}, part
    foreign = {n for n in vars(api.ForeignServer) if not n.startswith("_")}
    assert foreign == {"seen"}, foreign


def test_the_reconnect_pauses_grow_to_five_minutes():
    assert model.SESSION_PAUSES_S == (5, 15, 45, 135, 300)
    assert list(model.SESSION_PAUSES_S) == sorted(set(model.SESSION_PAUSES_S)), "паузы обязаны расти"


def test_the_limits_and_terms():
    assert model.QUEUE_PER_KIND == 8
    assert model.LINK_GONE_S == 600
    assert model.RETRY_AFTER_S == 600
    assert model.RELAY_WAIT_S == 180
    assert model.RELAY_MAX == relay.MAX_BYTES == 20 * 1024 * 1024, "предел копии разошёлся с проводом"


def test_the_relay_refusals_and_the_breaks():
    assert set(model.RelayWhy.__args__) == {"offline", "cut", "no_answer", "big", "empty", "refused", "gw_backup",
                                            "gw_bundle", "foreign"}
    assert model.RELAY == "relay"
    assert set(model.Broken.__args__) == {"", "no_space", "read_only", "io", "old_plumbing", "no_helper"}
    assert set(model.Delivery.__args__) == {"own", "peer_svc"}, \
        "просить повтор можно только то, что сервер умеет прислать снова"


def test_the_state_table_is_the_modules_and_stays_on_the_gateway():
    owners = tomllib.loads((Path(proto.__file__).with_name("owners.toml")).read_text(encoding="utf-8"))
    rec = owners["state"]["st_gw_channel"]
    assert rec["owner"] == "agent.gw.channel" and rec["keys"] == ["server", "queue", "retry"]
    assert rec["backup"] == "out" and rec["replica"] == "out", "состояние канала уехало в копию сервера"


def test_the_module_has_no_events_and_no_settings():
    """События шлюза серверу не идут, а у канала их нет вовсе: в каталоге нет записей за `agent.gw.channel`."""
    cat = tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    own = [k for k, v in cat.items() if isinstance(v, dict) and v.get("owner") == "agent.gw.channel"]
    assert own == [], own
    assert model.SETTINGS == ()
