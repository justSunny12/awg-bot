"""Слияние копии в ядре: ключи состояния результата — по правилам реестра на каждой линии и судьбе слота,
правило семейства выше правила записи, загрузчик держит `slot` только у форм с номером, одна транзакция на
читателя и шаги модулей, перенумерация и раскладка — без молчаливой перезаписи, копия файла базы не трогает
источник, клиент без службы хоста отвечает «не узнать».

Цена ошибки: ключ, взятый не с той базы, — на новом сервере чужая отметка загрузки («хост перезагружен»), чужой
код администратора или фраза копий, которую никто не знает; ключ снятого слота, оставшийся в результате, —
настройки шлюза, которого больше нет; шаг, упавший посередине без отката, — полслияния в базе.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, cast

import pytest

from awgbot.agent.kernel import merging, state
from awgbot.agent.kernel.host import HostClient, HostRefused
from awgbot.agent.kernel.merging import Ids, MergeError, Merging
from awgbot.agent.kernel.wholedb import Ro, copy_file, open_ro
from awgbot.agent.kernel.wiring import Built
from awgbot.proto import owners
from tests5.kit.db import kernel_db

R, O = "result", "other"
FATES: dict[int, Any] = {1: "gone", 2: "copy", 3: "live", 4: "added"}
NO_DB = cast(Ro, object())                        # копия′ шагам, которые её не читают

# ключ → ожидаемое значение результата на линии: та же / другая (вторая читается) / другая (не читается)
TABLE: list[tuple[str, tuple[str | None, str | None, str | None]]] = [
    ("rf_month_rx", (R, R, R)),                    # line (умолчание записи)
    ("private_dns_decision", (O, R, R)),           # copy
    ("host_boot_id", (R, O, R)),                   # current
    ("blocks_boot", (None, None, None)),           # reset
    ("backup_passphrase", (R, O, R)),              # phrase: живая задана
    ("backup_prints", (R, R, R)),                  # out
    ("gwkeep_1", (R, None, None)),                 # slot: снят (на той же линии — основа, живая)
    ("gwkeep_2", (O, R, R)),                       # slot: встаёт из копии
    ("gwkeep_3", (R, O, R)),                       # slot: текущий
    ("gwkeep_4", (R, O, R)),                       # slot: текущий, добавлен после копии
    ("gwkeep_5", (R, R, R)),                       # slot: номера нет в плане
    ("gwupd_1", (R, None, None)),                  # slot у ключа обновлений
    ("gwupd_3", (R, O, R)),
    ("update_checked_at", (R, O, R)),              # семейство update_ — current
    ("gw_join_1", (R, O, None)),                   # семейство current, слот снят: на другой — из живой, без неё — прочь
    ("gw_join_3", (R, O, R)),                      # семейство current выше slot записи
    ("gwlink_srv_ep_3", (R, R, R)),                # семейство out
    ("gw_chport_cur", (R, O, R)),                  # current: дальше — факты этого хоста
    ("gw_chport_prev", (R, O, R)),
    ("smb_tunnel_applied", (R, O, R)),
    ("lanmap_text", (R, R, R)),                    # line рядом в той же записи
]

# факты этого хоста: копия чужого сервера или прежнего времени не приносит их ни на какой линии
HOST_FACTS = {
    "st_traffic": ("traffic_boot_id", "rf_acct_gen", "rf_total_sample", "online_polled_at"),
    "st_peers": ("alive_at", "last_server_ok", "service_down_since"),
    "st_health": ("host_boot_id", "host_metrics"),
    "st_routing": ("routing_link_ok", "routing_host_boot_id"),
    "st_sshaccess": ("ssh_port_drift_seen",),
    "st_firewall": ("ssh_open_unresolved_seen",),
    "st_migration": ("awg_promoted_iface", "awg_restart_needed", "migration_prepare_iface"),
    "st_slots": ("gw_chport_cur", "gw_chport_prev", "smb_tunnel_applied"),
}
TABLE += [(k, (R, O, R)) for keys in HOST_FACTS.values() for k in keys if k not in dict(TABLE)]
# соседи тех же записей — решения и счётчики, а не факты: правило записи не задето
TABLE += [("rf_month_tx", (R, R, R)), ("online_count", (R, R, R)), ("migration_state", (R, R, R))]
# тревога о простое службы AWG сказана или нет — пара замера `service_down_since`; отметка начисления дней
# объявления на той же линии остаётся живой
TABLE += [("service_alert_sent", (R, O, R)), ("days_grant", (R, R, R))]


def test_each_fact_of_this_host_is_current_in_the_registry_of_its_owner():
    reg = owners.load()
    wrong = {(t, k): merging.rule(reg, t, k) for t, keys in HOST_FACTS.items() for k in keys
             if merging.rule(reg, t, k) != ("current", None)}
    assert not wrong, f"факты хоста не current: {wrong}"


def _db(path: Path, values: dict[str, str]) -> Any:
    kernel = kernel_db(path)
    with kernel.tx(immediate=True):
        for k, v in values.items():
            state.put(kernel.conn(), k, v)
    return kernel


def _merge(tmp_path: Path, line: str, here: dict[str, str], there: dict[str, str]) -> dict[str, str | None]:
    result = _db(tmp_path / "result.db", here)
    second = _db(tmp_path / "other.db", there)
    second.close()
    with open_ro(tmp_path / "other.db") as other:
        m = Merging(same=line == "same", other=None if line == "unreadable" else other, fates=FATES,
                    replaced=frozenset(), created_at="", copy={}, copy_db=other)
        merging.run(result, (), m)
    con = result.conn()
    got = {k: state.get(con, k) for k in set(here) | set(there)}
    result.close()
    return got


@pytest.mark.parametrize("line", ["same", "other", "unreadable"])
def test_each_state_key_follows_its_rule_on_each_line(tmp_path, line):
    keys = [k for k, _ in TABLE]
    got = _merge(tmp_path, line, {k: R for k in keys}, {k: O for k in keys})
    col = ("same", "other", "unreadable").index(line)
    wrong = {k: (got[k], want[col]) for k, want in TABLE if got[k] != want[col]}
    assert not wrong, f"ключи не по правилу на линии {line}: (есть, надо) {wrong}"


def test_taken_from_the_second_base_without_the_key_there_the_key_goes(tmp_path):
    got = _merge(tmp_path, "other", {"host_boot_id": R, "gwkeep_3": R}, {})
    assert got == {"host_boot_id": None, "gwkeep_3": None}


def test_a_key_only_in_the_copy_comes_by_the_copy_rule(tmp_path):
    got = _merge(tmp_path, "same", {}, {"private_dns_decision": O, "gwkeep_2": O, "host_boot_id": O})
    assert got == {"private_dns_decision": O, "gwkeep_2": O, "host_boot_id": None}


def test_the_phrase_of_the_copy_stays_when_the_live_has_none(tmp_path):
    got = _merge(tmp_path, "other", {"backup_passphrase": R}, {"backup_passphrase": ""})
    assert got["backup_passphrase"] == R


def test_the_family_rule_is_above_the_rule_of_the_record():
    reg = owners.load()
    assert reg.find_state("gw_join_7", table="st_slots").backup == "slot"
    assert merging.rule(reg, "st_slots", "gw_join_7") == ("current", 7)
    assert merging.rule(reg, "st_slots", "gwlink_srv_ep_7") == ("out", 7)
    assert merging.rule(reg, "st_slots", "gwkeep_12") == ("slot", 12)


_REG = '''
[state.st_kernel]
owner = "agent.kernel"
keys = ["db_line", "probe_N", "seen_*"]
data = []
'''


@pytest.mark.parametrize("backup", ['backup = "slot"', 'backup."*" = "slot"\nbackup.db_line = "line"'])
def test_the_loader_refuses_slot_at_a_form_without_a_number(backup):
    with pytest.raises(owners.OwnersError, match="slot"):
        owners.parse(_REG + backup + "\n")


def test_the_loader_takes_slot_at_the_numbered_forms_only():
    text = _REG.replace('"seen_*"', '"seen"') + 'backup."*" = "slot"\nbackup.db_line = "line"\nbackup.seen = "copy"\n'
    reg = owners.parse(text)
    assert [(k.form, k.backup) for k in reg.state] == [("db_line", "line"), ("probe_N", "slot"), ("seen", "copy")]


def test_the_shipped_slot_rule_stands_at_numbered_forms_of_slots_and_updates():
    reg = owners.load()
    slot = {(k.table, k.form) for k in reg.state if k.backup == "slot"}
    assert slot and all("N" in form for _t, form in slot)
    assert {t for t, _f in slot} == {"st_slots", "st_updates"}
    assert ("st_updates", "gwupd_N") in slot
    assert "update_" in reg.state_prefixes(backup="current")


def test_a_failing_step_rolls_back_the_keys_and_the_steps_before_it(tmp_path):
    result = _db(tmp_path / "result.db", {"host_boot_id": R})
    _db(tmp_path / "other.db", {"host_boot_id": O}).close()
    seen: list[str] = []

    def first(m: Merging) -> None:
        seen.append("first")
        state.put(result.conn(), "rf_month_rx", "written")

    def broken(m: Merging) -> None:
        seen.append("broken")
        raise MergeError("нет номера")

    steps = (Built("a", object, None, merge={"main": first}), Built("b", object, None),
             Built("c", object, None, merge={"main": broken}), Built("d", object, None, merge={"main": lambda m: seen.append("late")}))
    with open_ro(tmp_path / "other.db") as other:
        m = Merging(same=False, other=other, fates={}, replaced=frozenset(), created_at="", copy={}, copy_db=other)
        with pytest.raises(MergeError):
            merging.run(result, steps, m)
    con = result.conn()
    assert seen == ["first", "broken"], "шаги — по порядку, после отказа следующих нет"
    assert (state.get(con, "host_boot_id"), state.get(con, "rf_month_rx")) == (R, None), "отказ шага не откатил всё"


def test_the_steps_see_the_keys_already_merged(tmp_path):
    result = _db(tmp_path / "result.db", {"host_boot_id": R})
    _db(tmp_path / "other.db", {"host_boot_id": O}).close()
    got: list[str | None] = []
    with open_ro(tmp_path / "other.db") as other:
        m = Merging(same=False, other=other, fates={}, replaced=frozenset(), created_at="", copy={}, copy_db=other)
        seen = {"main": lambda m: got.append(state.get(result.conn(), "host_boot_id"))}
        merging.run(result, (Built("a", object, None, merge=seen),), m)
    assert got == [O]


def test_the_phases_go_in_order_and_each_runs_the_modules_in_their_order(tmp_path):
    result = _db(tmp_path / "result.db", {})
    _db(tmp_path / "other.db", {}).close()
    seen: list[str] = []
    steps = (Built("a", object, None, merge={"last": lambda m: seen.append("a."), "main": lambda m: seen.append("a"),
                                             "first": lambda m: seen.append("a!")}),
             Built("b", object, None, merge={"main": lambda m: seen.append("b"), "last": lambda m: seen.append("b.")}),
             Built("c", object, None, merge={"first": lambda m: seen.append("c!")}))
    with open_ro(tmp_path / "other.db") as other:
        m = Merging(same=False, other=other, fates={}, replaced=frozenset(), created_at="", copy={}, copy_db=other)
        merging.run(result, steps, m)
    assert seen == ["a!", "c!", "a", "b", "a.", "b."], "фазы — по порядку, внутри фазы — модули по слоям"


def test_ids_keep_one_number_per_row_and_tell_the_born():
    ids = Ids()
    ids.put("profile", "live", 7, 1, born=True)
    ids.put("device", "live", 3, 30)
    ids.put("device", "live", 4, 40)
    ids.put("device", "live", 3, 30)
    assert (ids.get("profile", "live", 7), ids.get("profile", "copy", 7), ids.get("device", "live", 9)) == (1, None, None)
    assert ids.pairs("device", "live") == [(3, 30), (4, 40)]
    assert ids.pairs("profile", "live", born=True) == [(7, 1)] and ids.pairs("profile", "live", born=False) == []
    with pytest.raises(MergeError):
        ids.put("device", "live", 3, 31)


def test_a_layout_file_named_twice_is_refused():
    m = Merging(same=True, other=None, fates={}, replaced=frozenset(), created_at="", copy={}, copy_db=NO_DB)
    m.put("awg/awg0.conf", b"one")
    with pytest.raises(MergeError):
        m.put("awg/awg0.conf", b"two")
    assert m.files == {"awg/awg0.conf": b"one"}


def test_copying_a_live_base_leaves_its_bytes_and_time_and_gives_one_file(tmp_path):
    live = _db(tmp_path / "live.db", {"host_boot_id": "b1"})
    live.close()
    src = tmp_path / "live.db"
    before, at = src.read_bytes(), os.stat(src).st_mtime_ns
    copy_file(src, tmp_path / "out.db")
    assert (src.read_bytes(), os.stat(src).st_mtime_ns) == (before, at)
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("out.db")) == ["out.db"]
    assert oct(os.stat(tmp_path / "out.db").st_mode & 0o777) == "0o600"
    with open_ro(tmp_path / "out.db") as got:
        assert got.state("host_boot_id") == "b1"
    with pytest.raises(FileExistsError):
        copy_file(src, tmp_path / "out.db")


def test_the_absent_host_refuses_every_call_as_unknown():
    client = HostClient.absent()
    with pytest.raises(HostRefused) as e:
        client.of("update", object).restore("/tmp/x")      # type: ignore[attr-defined]
    assert (e.value.refusal.code, e.value.refusal.why, e.value.refusal.op) == ("unavailable", "absent", "update.restore")


def test_a_family_rules_only_the_keys_its_table_holds():
    reg = owners.load()
    assert merging.rule(reg, "st_updates", "update_checked_at") == ("current", None)
    assert merging.rule(reg, "st_kernel", "update_checked_at") == ("line", None)


def test_a_gone_slot_keeps_the_live_current_families_on_the_other_line_and_drops_them_unreadable(tmp_path):
    for line, want in (("same", R), ("other", O), ("unreadable", None)):
        (tmp_path / line).mkdir()
        got = _merge(tmp_path / line, line, {"gw_join_1": R, "gwlink_line_1": R}, {"gw_join_1": O, "gwlink_line_1": O})
        assert got == {"gw_join_1": want, "gwlink_line_1": want}, line


def test_the_secret_file_over_bytes_reads_writes_and_gives_its_bytes():
    from awgbot.agent.kernel.secretfile import EnvBytes
    env = EnvBytes(b"# note\nGW_BOT_TOKEN_1=DUMMY\nOTHER=x\n", ["GW_BOT_TOKEN_1", "GW_BOT_TOKEN_2"])
    assert env.get("GW_BOT_TOKEN_1") == "DUMMY" and env.get("GW_BOT_TOKEN_2") is None
    env.put("GW_BOT_TOKEN_2", "DUMMY-2")
    assert env.drop("GW_BOT_TOKEN_1") and not env.drop("GW_BOT_TOKEN_1")
    assert env.data() == b"# note\nOTHER=x\nGW_BOT_TOKEN_2=DUMMY-2\n"
    with pytest.raises(KeyError):
        env.get("OTHER")


def test_the_read_only_secret_file_and_settings_refuse_to_write(tmp_path):
    from awgbot.agent.kernel.conf import Files
    from awgbot.agent.kernel.secretfile import EnvFile
    from awgbot.agent.subscription.model import THRESHOLDS
    path = tmp_path / "secrets.env"
    path.write_text("GW_BOT_TOKEN_1=DUMMY\n")
    env = EnvFile(path, ["GW_BOT_TOKEN_1"], read_only=True)
    assert env.get("GW_BOT_TOKEN_1") == "DUMMY"
    for write in (lambda: env.put("GW_BOT_TOKEN_1", "DUMMY-2"), lambda: env.drop("GW_BOT_TOKEN_1")):
        with pytest.raises(PermissionError):
            write()
    assert path.read_text() == "GW_BOT_TOKEN_1=DUMMY\n"
    files = Files(tmp_path, read_only=True)
    files.declare([THRESHOLDS])
    with pytest.raises(PermissionError):
        files.put(THRESHOLDS, [(60, "DUMMY")])
    assert not any(tmp_path.rglob("*.yaml"))

