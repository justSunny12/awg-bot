"""Договор `gw.keep` как данные: пометки правил, перечень операций, срок счёта линка, каталог событий, реестр состояния,
форма блока и место в порядке роли.

Цена ошибки: состояние копии настроек закрыто терминалу шлюза с неработающим ботом; блок с паролем ящика уезжает в реплику или
резервную копию; события возврата копии без владельца — строгий режим очереди их отвергает, человек не узнаёт, что
настройки вернулись или не вернулись; порт SSH или адреса имён уезжают в копию и ложатся на другую машину.
"""
from __future__ import annotations

import tomllib
from dataclasses import fields
from pathlib import Path
from typing import get_args

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.gw.keep import api, model
from awgbot.agent.gw.sshaccess.model import Saved
from awgbot.agent.roles import GATEWAY_ORDER
from awgbot.agent.wire.gwchan import keep
from awgbot.proto.ops import ops_of
from tests5.kit.events import CATALOG_PATH, shipped
from tests5.net._rules import Want, problems

from ._make import NOT_RETURNED, RETURNED, WAKERS

WANT = {"state": Want("read", ADMINS, ON_HOST), "tick": Want("act")}


def test_two_operations_with_the_rules_named_by_the_contract():
    assert problems("gwkeep", api.Api, WANT) == []


def test_only_the_gateway_serves_the_module_and_it_serves_everything():
    assert api.SERVED == {"gateway": frozenset(WANT)}


def test_the_tick_goes_to_the_host_and_the_state_is_instant():
    ops = ops_of(api.Api, "gw.keep")
    got = {name for name, fn in ops.items() if getattr(fn, "__op_time__", "") == "script"}
    assert got == {"tick"}, got


def test_there_is_no_question_about_the_copy_after_a_server_restore():
    """Восстановление сервера из копии шлюз не спрашивает: ни вида блока, ни раздела вопроса, ни признака «тогда в
    слоте было другое устройство», ни момента резервной копии в слове и в вопросе."""
    from awgbot.agent.gw.ask import model as ask_model
    from awgbot.agent.wire.gwchan import kinds
    assert "restore" not in kinds.KEEP_WHY and "restore" not in get_args(model.Why)
    assert "keep" not in get_args(ask_model.Section) and "keep" not in ask_model.ORDER
    assert "other" not in kinds.WORDS["keep_back"].fields and "from" not in kinds.WORDS["keep_back"].fields
    assert {f.name for f in fields(ask_model.KeepQ)} == {"source", "at", "groups"}, "поля вопроса копии — ровно эти"


def test_the_link_count_goes_not_more_often_than_six_hours():
    assert model.TRAFFIC_EVERY_S == 6 * 3600


def test_the_reasons_of_a_block_not_returned_are_settings_ssh_and_mail():
    assert set(get_args(model.NotReturned)) == {"settings", "ssh", "mail"}
    assert set(get_args(model.Why)) == {"device", "same"}


def test_the_module_has_no_settings_of_its_own():
    assert model.SETTINGS == ()


def test_the_events_are_owned_by_the_module_and_carry_codes():
    cat = shipped()
    for name in (RETURNED, NOT_RETURNED):
        assert cat.owner(name) == "agent.gw.keep", name
    assert set(cat.fields(RETURNED)) == {"groups", "at"}
    assert set(cat.fields(NOT_RETURNED)) == {"reason", "os"}
    raw = tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    owned = {k for k, v in raw.items() if isinstance(v, dict) and v.get("owner") == "agent.gw.keep"}
    assert owned == {RETURNED, NOT_RETURNED}, owned


def test_the_state_of_the_module_is_local_and_the_block_with_the_password_is_secret():
    import awgbot.proto as proto
    reg = tomllib.loads(Path(proto.__file__).with_name("owners.toml").read_text(encoding="utf-8"))
    rec = reg["state"]["st_gw_keep"]
    assert rec["owner"] == "agent.gw.keep"
    assert set(rec["keys"]) == {"base", "synced", "acked", "ask", "answered", "sent", "fw_pending"}
    assert rec["backup"] == "out"
    assert {"base", "ask"} <= set(rec["secret"])


def test_the_wakers_of_the_sync_tick_are_all_below_the_module():
    order = list(GATEWAY_ORDER)
    for name in WAKERS:
        assert order.index(name) < order.index("gw.keep"), name
    assert order.index("gw.keep") < order.index("gw.mon"), "монитор выше — его реакция зовёт tick сверху"


def test_the_ssh_port_and_name_addresses_have_no_place_in_the_block():
    """Порт SSH — факт устройства, адреса имён — факт резолвера: ни в форме блока, ни в `Saved`."""
    assert "SSH_PORT" not in keep.FW_KEYS
    assert set(Saved.__dataclass_fields__) == {"admin_extra", "filter", "allow"}
    got = keep.clean({"conf": {}, "fw": {"SSH_PORT": "2222", "SSH_FILTER": "1"}, "mail": None})
    assert dict(got.fw) == {"SSH_FILTER": "1"}
