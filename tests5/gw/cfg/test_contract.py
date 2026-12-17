"""Договор `gw.cfg` как данные: пометки правил, перечень операций, классы времени, сроки, настройка, каталог событий,
реестр состояния и место в порядке роли.

Цена ошибки: документ шлюза можно прочитать или дёрнуть с провода чужим ключом; чтение документа закрыто терминалу шлюза
без бота; аварийное правило аплинка срабатывает раньше десяти минут молчания (аплинк заменён без человека от сбоя
пробы); событие итога документа без владельца — строгий режим очереди отвергает его, человек не узнаёт, что документ
не применён; присланный и не вставший аплинк (конфиг с закрытым ключом) уезжает в реплику или копию.
"""
from __future__ import annotations

import tomllib
from typing import get_args

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.gw.cfg import api, model
from awgbot.agent.roles import GATEWAY_ORDER
from awgbot.proto.ops import ops_of
from tests5.kit.events import CATALOG_PATH, shipped
from tests5.net._rules import Want, problems

from ._make import (ACK_NOTE, APPLIED, EMERGENCY, REJECTED, ROLLBACK_FAILED, ROLLED_BACK, SWITCHED, UP_FAILED)

WANT = {"document": Want("read", ADMINS, ON_HOST), "prints": Want("read"), "tick": Want("act")}
OWNED = {APPLIED, REJECTED, SWITCHED, UP_FAILED, EMERGENCY, ROLLED_BACK, ROLLBACK_FAILED}


def _owners() -> dict:
    from pathlib import Path
    import awgbot.proto as proto
    return tomllib.loads((Path(proto.__file__).with_name("owners.toml")).read_text(encoding="utf-8"))


def test_three_operations_with_the_rules_named_by_the_contract():
    """Документ читают бот и терминал шлюза; прочее — только модули своего процесса (с провода не позвать)."""
    assert problems("gwcfg", api.Api, WANT) == []


def test_only_the_gateway_serves_the_module_and_it_serves_everything():
    assert api.SERVED == {"gateway": frozenset(WANT)}


def test_tick_goes_to_the_host_and_the_rest_is_instant():
    """Отпечатки снимка — только из локального: строки юнита даёт вызывающий, отпечатки конфигов — факты обхода."""
    ops = ops_of(api.Api, "gw.cfg")
    got = {name for name, fn in ops.items() if getattr(fn, "__op_time__", "") == "script"}
    assert got == {"tick"}, got


def test_the_module_asks_nothing():
    """Вопросов нет: ни порта `gw.ask.Asker`, ни памяток «оставить своё»."""
    from awgbot.agent.gw.cfg import serves
    assert not hasattr(serves, "Asker") and not hasattr(model, "Asked")


def test_the_section_states_and_doc_notes_are_closed_lists():
    assert set(get_args(model.SectionState)) == {"applied", "failed"}
    notes = set(get_args(model.DocNote))
    assert {"mail_ok", "mail_check_failed", "mail_gone", "uplink_refused", "uplink_reverted", "uplink_revert_failed",
            "uplink_revert_pending"} <= notes
    assert not notes & {"uplink_busy", "uplink_emergency", "uplink_emergency_same"}, "пояснения вопроса остались"
    assert not {n for n in notes if n.startswith(("reserve_", "quorum_"))}, "пояснения резерва и кворума остались"


def test_the_tick_waits_ten_minutes_of_silence_and_repeats_not_more_often():
    assert model.UPLINK_DEAD_S == 600 and model.EMERGENCY_GAP_S == 600


def test_the_server_name_setting_is_the_one_declared_key():
    s = model.SERVER_NAME
    assert model.SETTINGS == (s,)
    assert (s.key, s.default, s.file) == ("app.gateway.server_name", "", "agent/gateways.yaml")
    assert s.limits.max == 64 and s.settable is False


def test_every_event_of_the_module_is_owned_by_it_and_lives_on_the_gateway():
    cat = shipped()
    for name in OWNED:
        assert cat.has(name), f"{name} нет в каталоге"
        assert cat.owner(name) == "agent.gw.cfg", f"{name}: владелец {cat.owner(name)}"
    raw = tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    owned = {k for k, v in raw.items() if isinstance(v, dict) and v.get("owner") == "agent.gw.cfg"}
    assert owned == OWNED, f"каталог называет за модулем другое: {sorted(owned ^ OWNED)}"


def test_the_event_fields_are_codes_without_words():
    cat = shipped()
    assert set(cat.fields(APPLIED)) == {"sections", "notes"}
    assert set(cat.fields(REJECTED)) == {"reason", "section", "key"}
    assert set(cat.variants(UP_FAILED)) == {"refused", "reverted", "revert_failed"}
    assert set(cat.variants(ROLLED_BACK)) == set(cat.variants(ROLLBACK_FAILED)) == {"interrupted", "deferred"}
    assert set(cat.fields(EMERGENCY)) == {"same_device"}


def test_the_bot_switch_event_names_the_after_delivery_action_of_the_module():
    raw = tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    assert raw[SWITCHED]["after_ack"] == ACK_NOTE


def test_the_state_of_the_module_is_local_and_the_held_uplink_is_secret():
    rec = _owners()["state"]["st_gw_cfg"]
    assert rec["owner"] == "agent.gw.cfg"
    assert set(rec["keys"]) == {"doc", "held", "token_note"}
    assert rec["backup"] == "out" and rec["secret"] == ["held"]


def test_the_module_sits_above_join_and_below_keep_in_the_gateway_order():
    order = list(GATEWAY_ORDER)
    assert order.index("gw.join") < order.index("gw.cfg") < order.index("gw.keep") < order.index("gw.mon")
