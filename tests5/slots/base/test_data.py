"""Данные модуля slots в реестре владения (`proto/owners.toml`): таблица слотов, ключи состояния, файл фидов —
что у слотов, с какими правилами копии и реплики, и чего у них больше нет.

Цена ошибки: строка слота снова уходит каскадом базы вместе с устройством, а линк и токен остаются (новый шлюз
под тем же номером получает токен прежнего); ключ «чужая линия» не едет в копию или, наоборот, восстановление
копии переводит слот в прежнее состояние; адрес, доказанный шлюзом этому хосту, едет в копию на другой сервер;
ключи живости и резолвера администратора снова пишут слоты мимо владельцев.
"""
from __future__ import annotations

import tomllib

import pytest

import awgbot.proto as proto

REG = tomllib.loads((__import__("pathlib").Path(proto.__file__).with_name("owners.toml")).read_text(encoding="utf-8"))


def test_the_gateways_table_is_the_slots_with_a_reference_and_no_cascade():
    t = REG["db"]["gateways"]
    assert t["owner"] == "agent.slots"
    assert t["refs"] == {"device_id": "devices"}, "ссылка на устройство не та или с каскадом"
    assert t["trim"] == {"lan_subnets": "", "label": "", "lan_mode": 0}, "реплика несёт подсети, подписи или транзит"
    assert t["replica"] == {"pkg": "in", "merge": "cur"} and t["jrn"] == "хост"


def test_the_slot_keys_are_the_contract_list():
    st = REG["state"]["st_slots"]
    assert st["owner"] == "agent.slots"
    keys = set(st["keys"])
    assert {"gw_removed", "gwlink_line_N", "gwlink_srv_ep_N", "gw_bot_off_N", "gw_join_N", "gwkeep_N",
            "routing_gw_ping_N", "gwlink_error_N", "smb_tunnel_applied", "lanmap_text"} <= keys


@pytest.mark.parametrize("gone", ["gwlink_caps_N", "gwcfg_backup_q_nudged_N", "routing_gw_N_up_streak",
                                  "routing_gw_N_announced", "routing_gw_N_down_since", "gwlink_lan_feeds_at",
                                  "gwlink_lan_feeds_miss", "admin_dns_alert", "admin_dns_failed_once",
                                  "gwlink_own_cap_N", "gwlink_bundle_msg_N"])
def test_dropped_and_moved_keys_are_not_the_slots(gone):
    assert gone not in REG["state"]["st_slots"]["keys"], f"ключ {gone} снова у слотов"


def test_the_line_key_goes_into_the_backup_as_current_and_the_proven_address_stays_out():
    assert REG["stateprefix"]["gwlink_line_"] == {"backup": "current"}
    assert REG["stateprefix"]["gwlink_srv_ep_"] == {"backup": "out"}
    assert REG["stateprefix"]["gw_join_"] == {"backup": "current"}
    assert REG["state"]["st_slots"]["backup"] == {"gw_removed": "current", "gwlink_own_lists": "copy"}


@pytest.mark.parametrize("prefix", ["gw_", "gwcfg_", "gwlink_"])
def test_slot_key_families_never_replicate(prefix):
    assert REG["stateprefix"][prefix] == {"replica": "never"}


def test_the_feeds_file_belongs_to_the_slots():
    assert REG["file"]["/var/lib/awg-bot/lan-feeds.json"]["owner"] == "agent.slots"
