"""Самопроверка дополнений стенда порций S4 и S5 (`tests5/slots/cfg/_make.py`) без тела модуля: ответы нижних
по их договорам, конфиг аплинка, который примет проверка шлюза, раздел резерва туда и обратно, отпечатки «как у
шлюза», место стыка транспорта.

Цена ошибки: тесты документа сверяют сервер с отпечатками, которые шлюз посчитал бы иначе, — и падают на стенде,
или, хуже, проходят на документе, который настоящий шлюз отвергнет; ответ подставного нижнего не по его договору —
тело проверяется на данных, которых нижний не даёт; без транспорта тест «проходит» молча.
"""
from __future__ import annotations

import types
from typing import get_args

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import check_conf, doc, prints
from tests5.wire.gwchan import _make as words

from .._make import Lower, RiderStub, Trail
from ._make import (Sess, applied_cfg, bundle_of, device_pub, program_lower, reserve_section, section_prints,
                    uplink_text)


def _with_lower():
    w = types.SimpleNamespace(low=Lower())
    program_lower(w)
    return w


def test_the_uplink_of_configs_passes_the_check_of_the_gateway():
    """Конфиг подставного `configs.of_gateway` с открытым ключом устройства принимает `check_uplink`: иначе тесты
    документа видели бы отказ раздела там, где его нет."""
    up = doc.UplinkConf(conf=uplink_text(7), pubkey=device_pub(7), prev_pubkey="")
    check_conf.check_uplink(up)
    assert "DNS" not in uplink_text(7), "конфиг аплинка не в форме аплинка"


def test_the_lower_answers_follow_their_contracts():
    w = _with_lower()
    cfg = w.low.configs.of_gateway(device=3)
    assert cfg.device == 3 and "Table = off" in cfg.conf
    users = w.low.resolver.users()
    assert users.installed is True and str(users.own) == "10.8.0.1"
    params = w.low.peers.params(iface="awg0")
    assert params.port == 51820


def test_the_reserve_section_goes_there_and_back():
    body, pr, sec = reserve_section("away")
    assert doc.parse({"gen": 1, "hash": "0" * 16, "reserve": body}).reserve == sec
    assert pr == prints.reserve_print(sec) and len(pr) == 16
    check_conf.check_reserve(sec)


def test_the_prints_of_a_full_document_are_those_of_the_gateway():
    d = words.full_doc()
    got = section_prints(d)
    assert set(got) == set(doc.SECTIONS)
    assert got["bot"] == prints.bot_print(d.bot) and got["env"] == prints.env_print(d.env)
    assert applied_cfg(d)["gen"] == d.gen
    assert bundle_of(d)["lan_mode"] == d.env["LAN_MODE"]


def test_the_given_reserve_print_wins_over_a_recount():
    d = words.full_doc()
    assert section_prints(d, {"reserve": "f" * 16})["reserve"] == "f" * 16


def test_a_session_without_the_transport_fails_by_the_stitch_not_silently():
    gw = types.SimpleNamespace(transport=None)
    trail = Trail()
    up = types.SimpleNamespace(rider=lambda f: RiderStub(f, trail))
    w = types.SimpleNamespace(gws={1: gw}, up=up)
    with pytest.raises(pytest.fail.Exception) as e:
        Sess(w, 1)
    assert "транспорт" in str(e.value)


def test_the_drift_reads_are_closed_lists():
    """Элементы расхождения, на которые опираются тесты такта, — из закрытых перечней договора."""
    assert {"env", "contract"} <= set(get_args(m.DriftKind))
    assert {"lan_mode", "lan_subnets", "admin_ips"} <= set(get_args(m.DriftKey))
