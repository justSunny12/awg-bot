"""Договор `gw.host` как данные: правила операций, классы времени, секреты, сроки, перечни причин, реестр и порядок роли.

Цена ошибки: чтение линка, закрытое терминалу шлюза, — администратор шлюза с неработающим ботом не видит, жив ли линк; транзакция,
открытая с провода, — чужой ключ API переставляет линк до сервера; ответ с конфигом линка без пометки секрета —
закрытый ключ линка в журнале; срок пробы, укороченный «для скорости», — откат живого линка на медленной сети.
"""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import get_args

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.host import model as host_model
from awgbot.agent.peers import api as peers_api
from awgbot.agent.roles import GATEWAY_ORDER
from awgbot.proto.ops import ops_of
from tests5.kit.events import shipped
from tests5.net._rules import Want, problems

ROOT = Path(__file__).resolve().parents[3]

WANT = {
    "link": Want("read", ADMINS, ON_HOST), "uplink": Want("read", ADMINS, ON_HOST),
    "plumbing": Want("read", ADMINS, ON_HOST), "conf_seen": Want("read"), "issued": Want("read"), "owed": Want("read"), "uplink_pending": Want("read"), "probe": Want("read"), "unit": Want("read"),
    "table": Want("read"),
    "env": Want("read"),
    "link_conf": Want("read", secret=True), "uplink_conf": Want("read", secret=True), "link_peer": Want("read"),
    "observed": Want("act"), "heal": Want("act"),
    "reassert": Want("act"),
    "apply": Want("act"), "uplink_put": Want("act"), "uplink_keys_put": Want("act"), "uplink_recover": Want("act"), "link_recover": Want("act"),
    "link_switch": Want("act"), "uplink_follow": Want("act"),
    "quarantine_put": Want("act"), "install": Want("act"), "issued_raise": Want("act"), "month_merge": Want("act"),
}
# операции, что ходят к хосту скриптом или живым обходом, — класс «скрипт»; мгновенные — свои классы по умолчанию
SCRIPT = {"probe", "env", "link_conf", "uplink_conf", "link_peer", "heal", "reassert", "apply",
          "uplink_put", "uplink_keys_put", "uplink_recover", "link_recover", "link_switch", "uplink_follow",
          "quarantine_put", "install"}


def test_there_are_28_operations_with_the_rules_named_by_the_contract():
    assert len(WANT) == 28
    # общий помощник области «сеть» делит «модуль.операция» по первой точке — имя без точки даёт то же сравнение
    assert problems("gwhost", host_api.Api, WANT) == []


def test_only_the_gateway_serves_the_module_and_it_serves_everything():
    assert host_api.SERVED == {"gateway": frozenset(WANT)}


def test_long_operations_have_the_script_time_class_and_last_tick_reads_do_not():
    ops = ops_of(host_api.Api, "gw.host")
    got = {name for name, fn in ops.items() if getattr(fn, "__op_time__", "") == "script"}
    assert got == SCRIPT, f"класс «скрипт» расходится: лишние {sorted(got - SCRIPT)}, нет {sorted(SCRIPT - got)}"


def test_the_gateway_also_serves_the_awg_service_contract_with_its_three_operations():
    """Строка «сервер доступен» на шлюзе и «🔄 Обновить»/перезапуск линка идут через `peers.*` той же формы, что у
    сервера; лишняя или пропавшая операция — провод шлюза разошёлся с сервером."""
    assert set(ops_of(peers_api.Service, "peers")) == {"alive", "alive_refresh", "restart"}
    order = list(GATEWAY_ORDER)
    assert order.index("peers") == order.index("gw.host") + 1, "peers не сразу после gw.host в порядке роли"


def test_terms_and_reason_codes_are_the_contract_ones():
    m = host_model
    assert (m.REASSERT_GAP_S, m.LINK_PROBE_S, m.UNIT_WAIT_S, m.UPLINK_PROBE_S, m.UPLINK_STALE_S,
            m.INSTALL_WAIT_S, m.REASSERT_WAIT_S) == (600, 90, 300, 60, 180, 900, 600)
    assert (m.APPLYING, m.ACTIVATING, m.RETRYING) == ("applying", "activating", "retrying")
    assert not hasattr(m, "NOT_INSTALLED") and not hasattr(m, "NO_PEER"), "коды отказа, которых никто не ставит"
    assert set(get_args(m.ReassertState)) == {"done", "throttled", "timeout", "failed"}
    assert set(get_args(m.UplinkState)) == {"applied", "refused", "reverted", "revert_failed", "revert_pending"}
    assert set(get_args(m.ApplyWhy)) == {"", "still_applying", "unit_write", "store_write", "link_write",
                                         "link_refused", "link_not_run", "no_handshake", "reassert", "busy",
                                         "unknown"}
    assert set(get_args(m.ApplyBack)) == {"", "unit_restore", "link_restore", "unit_link_restore"}
    assert set(get_args(m.FollowState)) == {"fresh", "same", "set", "skip"}
    assert set(get_args(m.SkipWhy)) == {"", "no_uplink", "ip", "unresolved", "set_failed"}
    assert "unknown" in get_args(m.Handshake) and "unknown" in get_args(m.UnitState) and "unknown" in get_args(m.Mark)


def test_the_handshake_age_setting_is_one_rule_with_its_limits():
    s = host_model.HANDSHAKE_MAX_AGE
    assert s.key == "app.gateway.handshake_max_age" and s.default == 300
    assert host_model.SETTINGS == (s, host_model.UPLINK_INTERFACE)


def test_the_explicit_uplink_setting_is_empty_by_default_and_lies_with_the_gateway_settings():
    """Явный аплинк из настроек прежнего выпуска (`gateway.uplink_interface`): без него шлюз с несколькими
    интерфейсами AWG и без имени аплинка в итоге прогона остаётся «без аплинка»."""
    from awgbot.common import conflayout
    s = host_model.UPLINK_INTERFACE
    assert (s.key, s.default, s.file) == ("app.gateway.uplink_interface", "", "agent/gateways.yaml")
    assert s.limits.kind == "str" and s.limits.max == 15 and not s.settable
    assert conflayout.locate(s.key)[0] == s.file, "ключ лежит не в файле, который называет объявление"


def test_the_state_record_names_the_secret_keys_and_nothing_goes_to_backup():
    """Журнал транзакции аплинка и прежний конфиг линка несут ключи: без пометки секрета они попали бы в журнал."""
    rec = tomllib.loads((ROOT / "awgbot" / "proto" / "owners.toml").read_text(encoding="utf-8"))["state"]["st_gw_host"]
    assert rec["owner"] == "agent.gw.host"
    assert set(rec["keys"]) == {"seen", "conf_seen", "alive", "month", "month_got", "issued_at", "uplink_txn",
                                "link_txn", "owed"}
    assert set(rec["secret"]) == {"uplink_txn", "link_txn"}
    assert rec["backup"] == "out"


def test_the_module_owns_no_events():
    """Исходы транзакций модуль отдаёт вызывающему: своё событие дало бы второе сообщение к сообщению `gw.cfg`."""
    cat = shipped()
    assert [n for n in cat.names() if cat.owner(n) == "agent.gw.host"] == []


def test_the_link_liveness_threshold_is_a_working_rule_set_only_in_the_file():
    """Порог «линк жив» — рабочее правило (живость, поиск при смене ключей), не порог тревоги: с сервера не приходит,
    операцией не пишется."""
    from awgbot.agent.wire.gwchan import doc
    s = host_model.HANDSHAKE_MAX_AGE
    assert (s.key, s.default) == ("app.gateway.handshake_max_age", 300) and not s.settable
    assert s.key not in doc.WATCH_KEYS
