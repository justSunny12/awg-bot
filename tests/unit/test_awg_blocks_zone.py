"""Блокировки гостевого экземпляра: правила iptables в его сетевом пространстве.

Гостевой экземпляр к core хоста не ходит — его блокировки остаются прежним
путём (`infra/awg/blocks_zone.py`). Здесь те же проверки команд iptables, что
были у блокировок до переезда на core, но в гостевом режиме, и сторожа: ни
одного вызова core из гостя, клиент core гостю отказывает.
"""
from __future__ import annotations

import subprocess

import pytest

from awgbot.common import config
from awgbot.infra import awg, coreclient
from awgbot.proto.errors import RemoteError

pytestmark = pytest.mark.unit


def _cp(stdout=b"", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=b"")


@pytest.fixture(autouse=True)
def guest(monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)


def test_is_blocked_reads_returncode(monkeypatch):
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp(returncode=0))
    assert awg.is_blocked("10.8.0.5") is True
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp(returncode=1))
    assert awg.is_blocked("10.8.0.5") is False


def test_block_ip_inserts_drop_when_absent(monkeypatch):
    calls = []
    monkeypatch.setattr(awg, "is_blocked", lambda ip: False)
    monkeypatch.setattr(awg, "_exec", lambda args, **k: calls.append(args) or _cp())
    awg.block_ip("10.8.0.9")
    assert calls and calls[0][:5] == ["iptables", "-w", "5", "-I", "FORWARD"]   # -w: ждать замок xtables, не отказывать
    assert "10.8.0.9/32" in calls[0]


def test_block_ip_noop_when_already_blocked(monkeypatch):
    calls = []
    monkeypatch.setattr(awg, "is_blocked", lambda ip: True)
    monkeypatch.setattr(awg, "_exec", lambda args, **k: calls.append(args) or _cp())
    awg.block_ip("10.8.0.9")
    assert calls == []                                       # идемпотентно


def test_unblock_ip_deletes_drop(monkeypatch):
    calls = []
    present = [True]
    monkeypatch.setattr(awg, "is_blocked", lambda ip: present.pop() if present else False)
    monkeypatch.setattr(awg, "_exec", lambda args, **k: calls.append(args) or _cp())
    awg.unblock_ip("10.8.0.9")
    assert calls and calls[0][:5] == ["iptables", "-w", "5", "-D", "FORWARD"]


def test_unblock_ip_removes_every_duplicate_drop(monkeypatch):
    """Два DROP на адрес (гонка прежних выпусков, ручной iptables): снятие одного
    оставляло адрес заблокированным — unblock_ip снимает, пока -C видит правило."""
    rules = {"10.8.0.9": 2}

    def _exec(args, **k):
        if "-C" in args:
            return _cp(returncode=0 if rules["10.8.0.9"] > 0 else 1)
        if "-D" in args:
            rules["10.8.0.9"] -= 1
        return _cp()
    monkeypatch.setattr(awg, "_exec", _exec)
    awg.unblock_ip("10.8.0.9")
    assert rules["10.8.0.9"] == 0
    assert awg.is_blocked("10.8.0.9") is False


def test_unblock_ip_gives_up_when_the_rule_keeps_coming_back(monkeypatch):
    """-D «успешен», а -C всё ещё видит правило — не крутиться вечно."""
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp(returncode=0))
    with pytest.raises(awg.AwgError):
        awg.unblock_ip("10.8.0.9")


def test_block_ip_check_and_insert_are_one_critical_section(monkeypatch):
    """Два потока одновременно: проверка и вставка под одним замком — один DROP,
    а не по одному на поток."""
    import threading
    rules = {"n": 0}
    gate = threading.Barrier(2, timeout=5)

    def _exec(args, **k):
        if "-C" in args:
            return _cp(returncode=0 if rules["n"] else 1)
        rules["n"] += 1
        return _cp()
    monkeypatch.setattr(awg, "_exec", _exec)

    def worker():
        gate.wait()
        awg.block_ip("10.8.0.9")
    ts = [threading.Thread(target=worker) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    assert rules["n"] == 1, "DROP задвоился"


def test_blocked_ip_counts_sees_duplicates(monkeypatch):
    out = (b"-P FORWARD ACCEPT\n"
           b"-A FORWARD -s 10.8.0.9/32 -j DROP\n"
           b"-A FORWARD -s 10.8.0.9/32 -j DROP\n"
           b"-A FORWARD -s 10.8.0.3/32 -j DROP\n"
           b"-A FORWARD -i awg0 -j ACCEPT\n")
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp(stdout=out))
    assert awg.blocked_ip_counts() == {"10.8.0.9": 2, "10.8.0.3": 1}
    assert awg.blocked_ips() == {"10.8.0.9", "10.8.0.3"}


# ── гость и core хоста ───────────────────────────────────────────────────────
def test_guest_blocks_never_reach_the_host_core(monkeypatch, core_inproc):
    """Все пять функций блокировок в гостевом режиме обходятся без core: список
    гостя не ложится в список блокировок хоста, а сверка гостя его не чистит."""
    rules: list[str] = []

    def fake_exec(args, **kw):
        if "-S" in args:
            return _cp("".join(f"-A FORWARD -s {a}/32 -j DROP\n" for a in rules).encode())
        addr = args[args.index("-s") + 1].split("/")[0]
        if "-C" in args:
            return _cp(returncode=0 if addr in rules else 1)
        if "-I" in args:
            rules.insert(0, addr)
        elif "-D" in args and addr in rules:
            rules.remove(addr)
        return _cp()

    monkeypatch.setattr(awg, "_exec", fake_exec)
    awg.block_ip("10.8.0.9")
    assert awg.is_blocked("10.8.0.9") and awg.blocked_ips() == {"10.8.0.9"}
    assert awg.blocked_ip_counts() == {"10.8.0.9": 1}
    awg.unblock_ip("10.8.0.9")
    assert rules == []
    assert core_inproc.calls == [], f"гость позвал core хоста: {core_inproc.calls}"
    assert not core_inproc.kernel.set, "адрес гостя лёг в набор хоста"


def test_core_client_refuses_the_guest_before_any_connection(monkeypatch, core_inproc):
    """Забытая ветка гостевого режима в будущем фасаде не должна молча увести
    команды гостя в состояние хоста: клиент core отказывает до соединения."""
    with pytest.raises(RemoteError) as ei:
        coreclient.fw()
    assert ei.value.name == "denied" and ei.value.data.get("why") == "guest", ei.value
    assert core_inproc.calls == []


def test_host_mode_still_goes_through_core(monkeypatch, core_inproc):
    """Не гость — блокировки идут через core, iptables прежнего пути не зовётся."""
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(awg, "_exec", lambda *a, **k: pytest.fail("прежний путь iptables в режиме хоста"))
    awg.block_ip("10.8.0.9")
    assert core_inproc.kernel.set == ["10.8.0.9"]
