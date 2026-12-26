"""Договор `gw.channel` как данные: правила операций, постоянные сроков и пределов, порты, хранилище, каталог.

Цена ошибки: терминал шлюза или пакет перехода не могут прочитать, на связи ли шлюз; операцию отправки слова
можно позвать с провода; ритм переподключения ровный (маячок) или потолок очереди ответов размыт.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

import awgbot.proto as proto
from awgbot.agent.access.model import ADMINS, ON_HOST, rule_of
from awgbot.agent.gw.channel import api, model
from awgbot.agent.gw.channel import needs
from awgbot.proto.ops import kind_of


@pytest.mark.parametrize("op", ["state", "server"])
def test_the_reads_are_for_the_admin_from_the_chat_and_the_terminal(op):
    r = rule_of(getattr(api.Api, op))
    assert r is not None and r.roles == ADMINS and r.via == ON_HOST, r


@pytest.mark.parametrize("op", ["traffic", "send", "queue", "queue_drop", "snapshot_put", "retry_note", "retry_due",
                                "session_print", "hold", "reconnect"])
def test_the_transport_operations_are_in_process_only(op):
    """С сервера и с провода слово в канал не положить: только модули шлюза в своём процессе."""
    r = rule_of(getattr(api.Api, op))
    assert r is not None and not r.roles and not r.anyone, r


def test_the_kinds_of_operations():
    reads = {"state", "server", "traffic", "retry_due", "session_print"}
    for op in api.SERVED["gateway"]:
        assert kind_of(getattr(api.Api, op)) == ("read" if op in reads else "act"), op


def test_the_gateway_serves_exactly_twelve_operations():
    assert api.SERVED == {"gateway": frozenset({"state", "server", "traffic", "send", "queue", "queue_drop",
                                                "snapshot_put", "retry_note", "retry_due", "session_print",
                                                "hold", "reconnect"})}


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


def test_the_refusals_and_the_breaks():
    assert set(model.Broken.__args__) == {"", "no_space", "read_only", "io", "old_plumbing", "no_helper"}
    assert set(model.Delivery.__args__) == {"own", "peer_svc"}, \
        "просить повтор можно только то, что сервер умеет прислать снова"


def test_the_state_table_is_the_modules_and_stays_on_the_gateway():
    owners = tomllib.loads((Path(proto.__file__).with_name("owners.toml")).read_text(encoding="utf-8"))
    rec = owners["state"]["st_gw_channel"]
    assert rec["owner"] == "agent.gw.channel" and rec["keys"] == ["server", "queue", "retry"]
    assert rec["backup"] == "out", "состояние канала уехало в копию сервера"


def test_the_channel_has_no_copy_operations_or_job(ch):
    assert "gw.channel.relay" not in {j.name for j in ch.st.built.jobs}
    assert not {"relay", "backup_relay"} & api.SERVED["gateway"]
    assert not hasattr(ch.api, "backup_relay") and not hasattr(ch.api, "relay")
