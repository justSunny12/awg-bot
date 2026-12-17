"""Договор `gw.mon` как данные: правила операций, классы времени, настройки, сроки, листовые типы проверок, записи
каталога событий и реестра.

Цена ошибки: «🚑 Восстановить», открытое с провода, — чужой ключ API перезапускает обвязку шлюза; тревога линка без
письма «сразу» — шлюз с неработающим ботом молчит о мёртвом линке; отбой с письмом — ящик администратора забит
отбоями; ключ монитора вне копии настроек — после переустановки шлюза пороги тихо возвращаются к умолчаниям.
"""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import get_args

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw import model as leaf
from awgbot.agent.gw.mon import model as m
from awgbot.agent.roles import GATEWAY_ORDER
from awgbot.proto.ops import ops_of
from tests5.net._rules import Want, problems

from ._make import WAKE

ROOT = Path(__file__).resolve().parents[3]
OWNER = "agent.gw.mon"

WANT = {"state": Want("read", ADMINS, ON_HOST), "hardware": Want("read", ADMINS, ON_HOST),
        "refresh": Want("act", ADMINS, ON_HOST), "repair": Want("act", ADMINS, ON_HOST)}

# события владельца `agent.gw.mon`: серия → (тревога, отбой); разовое — `tg_route_healed`
ALARMS = {"evt_gateway_link_down", "evt_gateway_uplink_down", "evt_gateway_plumbing_broken",
          "evt_gateway_transit_broken", "evt_health_kernel_module_missing", "evt_health_power_low",
          "evt_health_overheat"}
CLEARS = {"evt_gateway_link_up", "evt_gateway_uplink_up", "evt_gateway_plumbing_restored",
          "evt_gateway_transit_restored", "evt_health_kernel_module_restored", "evt_health_power_restored",
          "evt_health_overheat_cleared"}
# письмо «сразу» (пока бот шлюза не работает — единственное, что уходит письмом): перечень срочных событий,
# которые шлюз шлёт письмом
MAIL_NOW = {"evt_gateway_link_down", "evt_gateway_uplink_down", "evt_gateway_plumbing_broken",
            "evt_health_power_low", "evt_health_overheat"}


def _catalog() -> dict[str, dict]:
    return tomllib.loads((ROOT / "awgbot/proto/events.toml").read_text(encoding="utf-8"))


def _owned() -> dict[str, dict]:
    return {k: v for k, v in _catalog().items() if isinstance(v, dict) and v.get("owner") == OWNER}


def test_there_are_four_operations_all_for_the_gateway_admin_on_the_host():
    """Операции монитора — чату бота шлюза и терминалу шлюза; ключом API и с сервера их не позвать."""
    # общий помощник делит «модуль.операция» по первой точке — имя без точки даёт то же сравнение
    assert problems("gwmon", mon_api.Api, WANT) == []
    assert mon_api.SERVED == {"gateway": frozenset(WANT)}


def test_live_operations_are_of_the_script_class_and_the_last_tick_read_is_instant():
    ops = ops_of(mon_api.Api, "gw.mon")
    got = {name for name, fn in ops.items() if getattr(fn, "__op_time__", "") == "script"}
    assert got == {"state", "refresh", "repair"}, f"класс «скрипт»: {sorted(got)}"


def test_repair_answers_the_reassert_outcome_of_the_plumbing():
    """Итог «🚑 Восстановить» — исход перевыставления обвязки (тип `Repaired` снят как дубль)."""
    from awgbot.agent.gw.host.model import Reasserted
    assert mon_api.Api.repair.__annotations__["return"] in (Reasserted, "Reasserted")


def test_the_eight_settings_with_their_defaults_limits_and_who_sets_them():
    """Ключи, умолчания и пределы — как у 4.2.0; три ключа экрана монитора задаёт сервер разделом наблюдения
    документа (операцией шлюза они не пишутся), порог температуры объявлен и на сервере — там его правят."""
    got = {s.key: s for s in m.SETTINGS}
    assert set(got) == {"app.gateway.monitor_minutes", "app.gateway.link_alert_loud", "app.gateway.temp_alert_c",
                        "app.gateway.link_alert_streak", "app.gateway.egress_alert_streak",
                        "app.gateway.egress_targets", "app.gateway.egress_port",
                        "app.gateway.egress_idle_multiplier"}
    defaults = {k: s.default for k, s in got.items()}
    assert defaults == {"app.gateway.monitor_minutes": 3, "app.gateway.link_alert_loud": True,
                        "app.gateway.temp_alert_c": 75, "app.gateway.link_alert_streak": 2,
                        "app.gateway.egress_alert_streak": 2, "app.gateway.egress_targets": ("77.88.8.8", "8.8.8.8"),
                        "app.gateway.egress_port": 53, "app.gateway.egress_idle_multiplier": 4}
    from awgbot.agent.slots import model as slots_model
    from awgbot.agent.wire.gwchan import doc
    assert {"app.gateway.monitor_minutes", "app.gateway.link_alert_loud", "app.gateway.temp_alert_c"} <= set(
        doc.WATCH_KEYS)
    assert {k for k, s in got.items() if s.settable} == {"app.gateway.temp_alert_c"}
    assert m.TEMP_ALERT_C in slots_model.SETTINGS, "порог температуры не объявлен на сервере"
    assert all(s.file == "agent/gateways.yaml" for s in m.SETTINGS)
    mm, temp = got["app.gateway.monitor_minutes"].limits, got["app.gateway.temp_alert_c"].limits
    assert (mm.kind, mm.lo, mm.hi) == ("int", 1, 1440) and (temp.kind, temp.lo, temp.hi) == ("int", 40, 100)


def test_terms_of_the_monitor_are_the_contract_ones():
    """Проба выхода наружу — не дольше 3 с на цель (правило «наружу ≤ 10 с»); снимок — не чаще раза в 2 с."""
    assert (m.POWER_STREAK, m.EGRESS_PROBE_S, m.EGRESS_RETURN_BYTES, m.PUSH_GAP_S) == (2, 3, 4096, 2)
    assert m.EGRESS_PROBE_S <= 10


def test_soft_groups_and_quiet_unknown_groups():
    """Мягкие группы — не авария обвязки; «не проверено» тихих групп — не проблема."""
    assert set(m.SOFT_GROUPS) == {"lan", "svc", "own"}
    assert set(m.QUIET_UNKNOWN) == {"svc", "own", "ssh"}
    assert set(get_args(leaf.Group)) == {"", "lan", "svc", "own", "ssh"}


def test_check_codes_name_ip_forward_and_egress_and_series_are_seven():
    codes = set(get_args(leaf.CheckCode))
    assert {"ip_forward", "egress", "link", "module", "transit", "ssh_port", "smb_own",
            "own_lists"} <= codes
    assert set(get_args(m.Series)) == {"link", "egress", "plumbing", "lan", "kernels", "power", "temp"}
    assert set(get_args(m.EgressBy)) == {"traffic", "probe", "cache"}
    assert set(get_args(m.ThrottleCode)) == {"under_voltage", "freq_capped", "throttled", "soft_temp_limit"}
    assert {"first_tick", "by_traffic", "by_probe", "unread", "off"} <= set(get_args(leaf.NoteCode))


def test_a_check_by_default_is_plumbing_switched_on_and_not_self_healing():
    c = leaf.Check(code="chains", ok=False)
    assert (c.group, c.off, c.heal, c.note) == ("", False, False, None)


def test_hardware_has_no_resources_of_its_own():
    """Ресурсы хоста ведёт `health`: у железа монитора нет процессора, памяти и диска (второй источник правды)."""
    fields = set(m.Hardware.__dataclass_fields__)
    assert not fields & {"cpu", "ram", "disk", "disk_pct", "ram_pct"}
    assert {"hostname", "temp_mc", "power", "smart", "kernels_total", "kernels_missing", "module", "at",
            "fresh"} == fields


def test_the_power_word_is_one_optional_field_of_two_slices():
    """Слово питания — один предмет: есть или нет; «сейчас» и «с загрузки» — его срезы, а не два своих «не знаю»."""
    assert set(m.Power.__dataclass_fields__) == {"now", "ever"}
    assert "Power" in m.__all__


def test_the_owner_records_of_the_catalog_are_seven_series_and_the_healed_route():
    owned = _owned()
    assert set(owned) == ALARMS | CLEARS | {"evt_gateway_tg_route_healed"}
    assert owned["evt_gateway_link_down"]["variants"] == ["loud", "calm"]


def test_alarms_arm_and_clears_disarm_their_series_after_delivery():
    owned = _owned()
    for kind in ALARMS:
        assert owned[kind].get("after_ack") == "gw.mon.streak_armed", kind
    for kind in CLEARS:
        assert owned[kind].get("after_ack") == "gw.mon.streak_disarmed", kind
        assert owned[kind].get("clears") is True, kind


def test_only_the_access_breaking_alarms_mail_at_once_and_no_clear_mails():
    """Письмо «сразу» — только у критичных тревог 4.2.0; у отбоев, транзита и ядер его нет."""
    owned = _owned()
    mailed = {k for k, v in owned.items() if v.get("mail_now")}
    assert mailed == MAIL_NOW
    assert not any(owned[k].get("mail_now") or owned[k].get("escalate") for k in CLEARS)
    assert "mail_now" not in owned["evt_gateway_link_down"].get("variant", {}).get("calm", {}), \
        "тихий вариант тревоги линка потерял письмо «сразу»"


def test_the_quiet_link_alarm_differs_only_by_its_sound():
    rec = _owned()["evt_gateway_link_down"]
    assert rec["urgency"] == "critical" and rec["variant"]["calm"] == {"urgency": "normal"}


def test_the_state_record_of_the_registry_is_local_and_out_of_backups():
    reg = tomllib.loads((ROOT / "awgbot/proto/owners.toml").read_text(encoding="utf-8"))
    rec = reg["state"]["st_gw_mon"]
    assert rec["owner"] == OWNER
    assert set(rec["keys"]) == {"health", "series:*"}
    assert rec["backup"] == "out"


def test_every_wake_name_of_the_push_tick_is_below_the_monitor():
    order = list(GATEWAY_ORDER)
    assert order[-1] == "gw.mon", "монитор — не верх роли шлюза"
    assert all(n in order and order.index(n) < order.index("gw.mon") for n in WAKE)
