"""Блокировки гостевого экземпляра: набор nftables в его сетевом пространстве.

Гостевой экземпляр к core хоста не ходит — блокировки он ставит сам
(`infra/awg/blocks_zone.py`): та же таблица, что core ставит на хосте, тем же
текстом и целиком одной операцией ядра. Прежние правила iptables зоны один
раз принимаются в набор и только потом снимаются. Здесь — команды, которые он
отдаёт, и сторожа: ни одного вызова core из гостя, клиент core гостю
отказывает.
"""
from __future__ import annotations

import json
import subprocess
import threading

import pytest

from awgbot.common import config
from awgbot.core.fw.drop import FAMILY, SET, TABLE, canonical, render
from awgbot.infra import awg, coreclient, zonexec
from awgbot.infra.awg import blocks_zone
from awgbot.proto.errors import RemoteError

pytestmark = pytest.mark.unit

NFT_LIST = ("nft", "-j", "list", "set", FAMILY, TABLE, SET)
NFT_LOAD = ("nft", "-f", "-")
IPT_LIST = ("iptables", "-w", "5", "-S", "FORWARD")


def _cp(stdout=b"", returncode=0, stderr=b""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class Zone:
    """Ядро зоны: набор nft (нет таблицы — `None`) и цепочка FORWARD iptables —
    под исполнителем зоны (`spawn` на месте запуска программ)."""

    def __init__(self, forward=()):
        self.set = None
        self.forward = list(forward)
        self.log: list[tuple] = []
        self.loads: list[str] = []
        self.fail_load = False
        self.no_iptables = False

    def spawn(self, args, input=None, timeout=None, **kw):
        if input is not None:
            return self.exec_i(args, input)
        return self.exec(args)

    def exec(self, args, **kw):
        args = tuple(args)
        self.log.append(args)
        if args == NFT_LIST:
            if self.set is None:
                return _cp(returncode=1)
            return _cp(json.dumps({"nftables": [{"metainfo": {}}, {"set": {"elem": list(self.set)}}]}).encode())
        if args[0] == "iptables":
            if self.no_iptables:
                raise FileNotFoundError(2, "No such file or directory", "iptables")
            if args == IPT_LIST:
                return _cp(("-P FORWARD ACCEPT\n" + "".join(r + "\n" for r in self.forward)).encode())
            if "-D" in args:
                rule = "-A FORWARD -s " + args[args.index("-s") + 1] + " -j DROP"
                if rule in self.forward:
                    self.forward.remove(rule)
                    return _cp()
                return _cp(returncode=1)
        raise AssertionError(f"нежданная команда: {args}")

    def exec_i(self, args, input_data, **kw):
        args = tuple(args)
        self.log.append(args)
        assert args == NFT_LOAD, args
        if self.fail_load:
            return _cp(returncode=1, stderr=b"Error: Could not process rule")
        text = input_data.decode("ascii")
        self.loads.append(text)
        line = next((ln for ln in text.splitlines() if "elements" in ln), "")
        self.set = [a.strip() for a in line.split("{")[1].split("}")[0].split(",")] if line else []
        return _cp()


def rule(addr: str) -> str:
    return f"-A FORWARD -s {addr}/32 -j DROP"


@pytest.fixture(autouse=True)
def guest(monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(blocks_zone, "_moved", False)


@pytest.fixture
def zone(monkeypatch):
    z = Zone()
    monkeypatch.setattr(zonexec, "_spawn", z.spawn)
    return z


# ── набор ────────────────────────────────────────────────────────────────────
def test_block_puts_the_whole_table_in_one_nft_command(zone):
    awg.block_ip("10.8.0.9")
    assert zone.set == ["10.8.0.9"]
    assert zone.loads == [render(["10.8.0.9"])], "текст таблицы гостя разошёлся с тем, что core ставит на хосте"
    assert [c for c in zone.log if c == NFT_LOAD] == [NFT_LOAD]


def test_block_keeps_the_addresses_already_blocked(zone):
    awg.block_ip("10.8.0.9")
    awg.block_ip("10.8.0.2")
    assert zone.set == ["10.8.0.2", "10.8.0.9"], "набор не по возрастанию адреса или адрес потерян"
    assert zone.loads[-1] == render(canonical(["10.8.0.9", "10.8.0.2"]))


def test_block_is_idempotent_and_does_not_touch_the_kernel_twice(zone):
    awg.block_ip("10.8.0.9")
    n = len(zone.loads)
    awg.block_ip("10.8.0.9")
    assert len(zone.loads) == n


def test_unblock_removes_only_its_address(zone):
    awg.block_ip("10.8.0.9")
    awg.block_ip("10.8.0.2")
    awg.unblock_ip("10.8.0.9")
    assert zone.set == ["10.8.0.2"]


def test_unblock_of_an_absent_address_does_not_touch_the_kernel(zone):
    awg.unblock_ip("10.8.0.9")
    assert zone.loads == [] and zone.set is None


def test_unblocking_the_last_address_leaves_an_empty_table(zone):
    awg.block_ip("10.8.0.9")
    awg.unblock_ip("10.8.0.9")
    assert zone.set == [] and "elements" not in zone.loads[-1]


def test_without_the_table_nobody_is_blocked(zone):
    assert awg.is_blocked("10.8.0.9") is False
    assert awg.blocked_ips() == set() and awg.blocked_ip_counts() == {}
    assert zone.loads == [], "чтение поставило таблицу"


def test_reads_look_into_the_kernel_set(zone):
    zone.set = ["10.8.0.2", "10.8.0.9"]
    assert awg.is_blocked("10.8.0.9") and not awg.is_blocked("10.8.0.3")
    assert awg.blocked_ips() == {"10.8.0.2", "10.8.0.9"}
    assert awg.blocked_ip_counts() == {"10.8.0.2": 1, "10.8.0.9": 1}


@pytest.mark.parametrize("fn", [awg.block_ip, awg.unblock_ip, awg.is_blocked])
@pytest.mark.parametrize("bad", ["", "10.8.0", "10.8.0.9/32", "10.8.0.9; id", "fd00::1"])
def test_bad_address_is_refused_before_any_command(zone, fn, bad):
    with pytest.raises(awg.AwgError):
        fn(bad)
    assert zone.log == []


def test_unreadable_nft_answer_is_an_error_not_an_empty_set(zone, monkeypatch):
    """Ответ nft не по форме — отказ: принять его за пустой набор значило бы
    следующей командой стереть все блокировки."""
    monkeypatch.setattr(zonexec, "_spawn", lambda args, **kw: _cp(b"not json") if tuple(args) == NFT_LIST
                        else zone.spawn(args, **kw))
    with pytest.raises(awg.AwgError):
        awg.block_ip("10.8.0.9")
    assert zone.loads == []


def test_no_address_is_lost_between_threads(zone):
    addrs = [f"10.8.0.{i}" for i in range(2, 32)]
    threads = [threading.Thread(target=awg.block_ip, args=(a,)) for a in addrs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not any(t.is_alive() for t in threads)
    assert sorted(zone.set) == sorted(addrs), f"потеряно: {sorted(set(addrs) - set(zone.set))}"


# ── прежние правила iptables зоны ────────────────────────────────────────────
def test_legacy_rules_go_into_the_set_and_only_then_are_removed(zone):
    zone.forward = [rule("10.8.0.7"), rule("10.8.0.5"), rule("10.8.0.7")]          # с дублем
    awg.block_ip("10.8.0.9")
    assert zone.set == ["10.8.0.5", "10.8.0.7", "10.8.0.9"]
    assert zone.forward == [], "прежние правила (и дубль) не сняты"
    first_load = zone.log.index(NFT_LOAD)
    deletes = [i for i, c in enumerate(zone.log) if c[0] == "iptables" and "-D" in c]
    assert deletes and first_load < min(deletes), "правило снято раньше, чем адрес встал в набор"
    assert zone.loads[0] == render(["10.8.0.5", "10.8.0.7"]), "первым в ядро встал не принятый список"


def test_a_read_also_moves_the_legacy_rules(zone):
    """Сверка начинает с чтения: адрес, закрытый только прежним правилом, она
    должна увидеть заблокированным, а не снять и поставить заново."""
    zone.forward = [rule("10.8.0.7")]
    assert awg.blocked_ips() == {"10.8.0.7"}
    assert zone.forward == []


@pytest.mark.parametrize("foreign", [
    "-A FORWARD -s 10.8.0.7/32 -j DROP_LOG",
    "-A FORWARD -s 10.8.0.7/32 -i awg0 -j DROP",
    "-A FORWARD -s 10.8.0.0/24 -j DROP",
    "-A FORWARD -s 10.8.0.7/32 -m comment --comment x -j DROP",
    "-A INPUT -s 10.8.0.7/32 -j DROP",
    "-A FORWARD -s 999.1.1.1/32 -j DROP",
])
def test_rules_of_another_shape_are_neither_adopted_nor_removed(zone, foreign):
    zone.forward = [foreign]
    awg.block_ip("10.8.0.9")
    assert zone.set == ["10.8.0.9"] and zone.forward == [foreign]


def test_legacy_rules_are_moved_once_per_process(zone):
    zone.forward = [rule("10.8.0.7")]
    awg.block_ip("10.8.0.9")
    lists = [c for c in zone.log if c == IPT_LIST]
    awg.block_ip("10.8.0.2")
    awg.unblock_ip("10.8.0.7")
    assert [c for c in zone.log if c == IPT_LIST] == lists, "цепочка читается на каждую команду"
    assert zone.set == ["10.8.0.2", "10.8.0.9"], "разблокированный адрес вернулся из прежних правил"


def test_when_the_set_does_not_stand_the_rules_stay_and_the_move_is_retried(zone):
    zone.forward = [rule("10.8.0.7")]
    zone.fail_load = True
    with pytest.raises(awg.AwgError):
        awg.block_ip("10.8.0.9")
    assert zone.forward == [rule("10.8.0.7")], "правило снято, хотя набор не встал: окно без блокировки"
    zone.fail_load = False
    awg.block_ip("10.8.0.9")
    assert zone.set == ["10.8.0.7", "10.8.0.9"] and zone.forward == []


def test_an_unreadable_chain_is_retried_by_the_next_command_not_given_up(zone, monkeypatch):
    """Цепочка FORWARD зоны не прочиталась (замок xtables занят дольше срока,
    код 4): прежние правила не считаются принятыми — следующая команда
    читает снова и переносит их. Прежде перенос отмечался сделанным и при
    отказе чтения: прежнее правило держало адрес закрытым до перезапуска
    процесса гостя, хотя из набора его давно сняли."""
    zone.forward = [rule("10.8.0.5")]
    real = zone.spawn
    locked = [True]

    def exec_(args, **kw):
        if tuple(args) == IPT_LIST and locked[0]:
            zone.log.append(tuple(args))
            return _cp(returncode=4)
        return real(args, **kw)
    monkeypatch.setattr(zonexec, "_spawn", exec_)
    awg.block_ip("10.8.0.9")
    assert zone.set == ["10.8.0.9"] and zone.forward == [rule("10.8.0.5")], (zone.set, zone.forward)
    locked[0] = False
    awg.unblock_ip("10.8.0.5")
    assert zone.forward == [], f"прежнее правило осталось держать адрес: {zone.forward}"
    assert zone.set == ["10.8.0.9"], zone.set
    assert awg.is_blocked("10.8.0.5") is False
    lists = [c for c in zone.log if c == IPT_LIST]
    awg.block_ip("10.8.0.2")
    assert [c for c in zone.log if c == IPT_LIST] == lists, "после удачного переноса цепочка читается снова"


def test_without_iptables_there_is_nothing_to_move(zone):
    zone.no_iptables = True
    awg.block_ip("10.8.0.9")
    assert zone.set == ["10.8.0.9"]


# ── гость и core хоста ───────────────────────────────────────────────────────
def test_guest_blocks_never_reach_the_host_core(zone, core_inproc):
    """Все пять функций блокировок в гостевом режиме обходятся без core: список
    гостя не ложится в список блокировок хоста, а сверка гостя его не чистит."""
    awg.block_ip("10.8.0.9")
    assert awg.is_blocked("10.8.0.9") and awg.blocked_ips() == {"10.8.0.9"}
    assert awg.blocked_ip_counts() == {"10.8.0.9": 1}
    awg.unblock_ip("10.8.0.9")
    assert core_inproc.calls == [], f"гость позвал core хоста: {core_inproc.calls}"
    assert not core_inproc.kernel.set, "адрес гостя лёг в набор хоста"


def test_core_client_refuses_the_guest_before_any_connection(core_inproc):
    """Забытая ветка гостевого режима в будущем фасаде не должна молча увести
    команды гостя в состояние хоста: клиент core отказывает до соединения."""
    with pytest.raises(RemoteError) as ei:
        coreclient.fw()
    assert ei.value.name == "denied" and ei.value.data.get("why") == "guest", ei.value
    assert core_inproc.calls == []


def test_host_mode_still_goes_through_core(monkeypatch, core_inproc):
    """Не гость — блокировки идут через core, сам процесс команд не зовёт."""
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(zonexec, "_spawn", lambda *a, **k: pytest.fail("команда своими руками в режиме хоста"))
    awg.block_ip("10.8.0.9")
    assert core_inproc.kernel.set == ["10.8.0.9"]
