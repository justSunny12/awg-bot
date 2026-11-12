"""Снятие прежних ворот SSH — у core: цепочка iptables `AWGBOT_SSH` с переходами
(`fw.legacy_gate_drop`, `core/fw/legacy.py`), строки `PostUp` стража в конфиге
интерфейса (`iface.postup_drop`) и фасад агента поверх обеих
(`infra/awg/blocks.py`).

Хост — подставной (`FakeHost`): цепочки iptables — `GateKernel` ниже, конфиги
интерфейсов — `Awg` из `tests/corekit.py`.

Цена ошибки:
- занятый замок xtables принят за «перехода нет» — снятие отвечает «чисто»,
  флаг базы ставится, и прежняя цепочка остаётся в ядре навсегда: дублирует
  таблицу файервола и мешает разбору отказов входа;
- цикл снятия переходов без предела — iptables, отвечающий успехом без конца,
  держит поток core до срока операции и дальше;
- вместе со строкой стража из конфига ушла чужая строка `PostUp` (маскарад,
  пересылка) — после перезапуска интерфейса у пользователей нет интернета;
- правка конфига мимо замка интерфейса — пир, добавленный в это же время,
  затёрт прочитанным раньше текстом: человек получил конфиг, а пира нет;
- слово от соседа принято меткой — той же командой снимаются любые строки
  `PostUp` сервера;
- отказ core принят фасадом за «снимать нечего» — флаг базы ставится при
  стоящих воротах; гостевой экземпляр дошёл до core — правит файервол хоста.
"""
from __future__ import annotations

import logging
import subprocess
import threading
import time

import pytest

from awgbot.common import config, timeouts
from awgbot.core.fw import api as fw_api
from awgbot.core.fw import legacy
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import POSTUP_MARKERS, Peer
from awgbot.core.os import gate, xtables
from awgbot.core.os.host import Done
from awgbot.infra import awg, coreclient, zonexec
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import Awg, FakeHost, core_over, wgkey

pytestmark = pytest.mark.unit

CHAIN = legacy.CHAIN
IPT = ("iptables", "-w", "2")
LOCKED = Done(4, "", "Another app is currently holding the xtables lock. Perhaps you want to use the -w option?\n")
GUARD_LINE = f"PostUp = iptables -N {CHAIN} 2>/dev/null || true; iptables -A {CHAIN} -j DROP; true\n"
KEEP_LINE = "PostUp = iptables -A FORWARD -i %i -j ACCEPT\n"
PRIV, K1 = wgkey("PRIV"), wgkey("K1")
CONF = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.9.1.1/24\nListenPort = 43125\n"
        f"{GUARD_LINE}{KEEP_LINE}  PostUp = iptables -I INPUT -j {CHAIN}\nPostDown = iptables -D INPUT -j {CHAIN}\n"
        f"\n[Peer]\nPublicKey = {K1}\nAllowedIPs = 10.9.1.2/32\n")
CLEAN = CONF.replace(GUARD_LINE, "").replace(f"  PostUp = iptables -I INPUT -j {CHAIN}\n", "")


class GateKernel:
    """Прежние ворота в ядре: сколько переходов в цепочку стоит в INPUT и
    FORWARD и есть ли сама цепочка. `-D <хук> -j <цепочка>` снимает один
    переход (нет — код 1, цепочки нет вовсе — код 2, как у nft-варианта),
    `-F` и `-X` — содержимое и цепочку (нет — код 1). Чужое в FORWARD уходит
    `other` (у `LocalCore` — ядру блокировок)."""

    def __init__(self, host, *, jumps=(0, 0), chain=False, other=None):
        self.jumps = {"INPUT": jumps[0], "FORWARD": jumps[1]}
        self.chain = chain
        self.other = other
        for hook in self.jumps:
            host.on((*IPT, "-D", hook), self.unhook)
        host.on((*IPT, "-F"), self.flush)
        host.on((*IPT, "-X"), self.delete)

    def unhook(self, argv, stdin):
        hook, rest = argv[4], list(argv[5:])
        if rest != ["-j", CHAIN]:
            assert self.other is not None, f"нежданное правило: {argv}"
            return self.other(argv, stdin)
        if not self.chain:
            return Done(2, "", f"iptables v1.8.9 (nf_tables): Chain '{CHAIN}' does not exist\n")
        if not self.jumps[hook]:
            return Done(1, "", "iptables: Bad rule (does a matching rule exist in that chain?).\n")
        self.jumps[hook] -= 1
        return Done(0, "", "")

    def flush(self, argv, stdin):
        assert list(argv[4:]) == [CHAIN], argv
        return Done(0, "", "") if self.chain else Done(1, "", "iptables: No chain/target/match by that name.\n")

    def delete(self, argv, stdin):
        assert list(argv[4:]) == [CHAIN], argv
        if not self.chain:
            return Done(1, "", "iptables: No chain/target/match by that name.\n")
        if any(self.jumps.values()):
            return Done(4, "", "iptables v1.8.9 (nf_tables):  CHAIN_USER_DEL failed (Device or resource busy)\n")
        self.chain = False
        return Done(0, "", "")


class Env:
    def __init__(self, **gate_kw):
        self.host = FakeHost()
        self.kernel = GateKernel(self.host, **gate_kw)
        self.awg = Awg(self.host).put("awg0", CONF)
        self.core = core_over(self.host)
        self.fw, self.iface = self.client()

    def client(self, cls="agent"):
        self.ip = InProc(self.core.dispatcher, client=cls, part=cls, via="core")
        self.ip.hello()
        return remote(fw_api.Api, "fw", self.ip), remote(iface_api.Api, "iface", self.ip)

    def ipt(self):
        return [c[3:] for c in self.host.commands() if c[:3] == IPT]

    def writes(self):
        return [e for e in self.host.events if e.kind == "write"]


def _refusal(call, *args):
    with pytest.raises(RemoteError) as ei:
        call(*args)
    return ei.value


# ── fw.legacy_gate_drop: цепочка и переходы ──────────────────────────────────

def test_the_operations_are_acts_of_the_apply_class():
    fw, iface = ops_of(fw_api.Api, "fw"), ops_of(iface_api.Api, "iface")
    assert kind_of(fw["legacy_gate_drop"]) == "act" and kind_of(iface["postup_drop"]) == "act"
    assert time_ms(fw["legacy_gate_drop"]) == time_ms(iface["postup_drop"]) == timeouts.CLASS_MS["apply"]


def test_jumps_and_the_chain_are_removed_and_the_answer_says_so():
    env = Env(jumps=(2, 1), chain=True)
    assert env.fw.legacy_gate_drop() is True
    assert env.kernel.jumps == {"INPUT": 0, "FORWARD": 0} and env.kernel.chain is False
    assert env.ipt() == [("-D", "INPUT", "-j", CHAIN)] * 3 + [("-D", "FORWARD", "-j", CHAIN)] * 2 + [
        ("-F", CHAIN), ("-X", CHAIN)], env.ipt()
    assert env.writes() == [], "команда файервола тронула файл"


def test_a_chain_without_jumps_is_still_removed():
    env = Env(chain=True)
    assert env.fw.legacy_gate_drop() is True and env.kernel.chain is False


@pytest.mark.parametrize("chain", [False], ids=["no-chain"])
def test_nothing_to_remove_is_false_and_the_chain_is_not_deleted(chain):
    env = Env(chain=chain)
    assert env.fw.legacy_gate_drop() is False
    assert ("-X", CHAIN) not in env.ipt(), env.ipt()
    assert env.fw.legacy_gate_drop() is False, "повтор обязан быть таким же"


def test_the_removal_is_idempotent():
    env = Env(jumps=(1, 1), chain=True)
    assert env.fw.legacy_gate_drop() is True
    assert env.fw.legacy_gate_drop() is False


def test_jumps_that_never_end_stop_at_the_limit():
    """iptables, отвечающий успехом без конца (сбой, обёртка), не держит поток:
    предел на каждую цепочку, и операция отвечает."""
    env = Env(chain=True)
    for hook in legacy.HOOKS:
        env.host.on((*IPT, "-D", hook), Done(0, "", ""))
    assert env.fw.legacy_gate_drop() is True
    assert sum(1 for a in env.ipt() if a[0] == "-D") == len(legacy.HOOKS) * legacy.DUPES_MAX


def test_a_chain_that_cannot_be_deleted_is_logged_not_refused(caplog):
    """Пустая цепочка без переходов ничего не решает: не удалилась (на неё
    ссылается чужое правило) — строка в журнал, а не вечный повтор снятия."""
    env = Env(jumps=(1, 0), chain=True)
    env.host.on((*IPT, "-X"), Done(4, "", "CHAIN_USER_DEL failed (Device or resource busy)\n"))
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        assert env.fw.legacy_gate_drop() is True
    assert any("не удалена" in r.getMessage() for r in caplog.records), caplog.text


# ── замок xtables — отказ `busy`, а не «правила нет» ────────────────────────

@pytest.mark.parametrize("where", [("-D", "INPUT"), ("-D", "FORWARD"), ("-F",), ("-X",)], ids=lambda w: "".join(w))
@pytest.mark.parametrize("code", [4, 1], ids=["code-4", "accepted-code"])
def test_a_held_xtables_lock_is_busy_at_any_step(where, code):
    """Какой бы код ни вернула программа и на каком бы шаге ни встала: занятый
    замок — «не исполнено», а не «перехода нет» и не «цепочки нет»."""
    env = Env(jumps=(1, 1), chain=True)
    env.host.on((*IPT, *where), Done(code, "", LOCKED.err))
    err = _refusal(env.fw.legacy_gate_drop)
    assert (err.name, err.data) == ("busy", {"why": "xtables"}), err
    assert env.kernel.chain is True, "цепочка снята при занятом замке"


def test_after_the_lock_is_released_the_repeat_finishes_the_work():
    env = Env(jumps=(1, 1), chain=True)
    env.host.on((*IPT, "-D", "FORWARD"), LOCKED)
    assert _refusal(env.fw.legacy_gate_drop).name == "busy"
    assert env.kernel.jumps == {"INPUT": 0, "FORWARD": 1}
    env.host.on((*IPT, "-D", "FORWARD"), env.kernel.unhook)
    assert env.fw.legacy_gate_drop() is True
    assert env.kernel.jumps == {"INPUT": 0, "FORWARD": 0} and env.kernel.chain is False


# ── отказ программы ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer, name, why", [
    (Done(3, "", "iptables v1.8.9 (legacy): can't initialize iptables table `filter': Permission denied\n"), "failed", None),
    (Done(4, "", "iptables: Resource temporarily unavailable.\n"), "failed", None),
    (ApiError("failed", {"cmd": "iptables", "why": "timeout", "tail": ""}), "failed", "timeout"),
], ids=["code-3", "code-4-no-lock", "hung"])
@pytest.mark.parametrize("where", [("-D", "INPUT"), ("-F",)], ids=["unhook", "flush"])
def test_a_program_that_fails_is_a_refusal_not_nothing_to_remove(answer, name, why, where):
    env = Env(jumps=(1, 1), chain=True)
    env.host.on((*IPT, *where), answer)
    err = _refusal(env.fw.legacy_gate_drop)
    assert err.name == name and err.data.get("why") == why and err.data.get("cmd") == "iptables", err
    assert env.kernel.chain is True


def test_a_host_without_iptables_has_nothing_to_remove():
    """Программы `iptables` на хосте нет — цепочки нет и быть не могло (её ставила та же
    программа): ответ «снимать нечего», а не отказ, который вызывающий повторял бы на каждом старте."""
    env = Env(jumps=(0, 0), chain=False)
    env.host.on((*IPT, "-D", "INPUT"), ApiError("unavailable", {"cmd": "iptables"}))
    assert env.fw.legacy_gate_drop() is False
    assert [e.argv[len(IPT):][:2] for e in env.host.events if e.kind == "run"] == [("-D", "INPUT")]


def test_every_program_gets_a_deadline_longer_than_the_xtables_wait_and_shorter_than_the_class():
    env = Env(jumps=(1, 1), chain=True)
    env.fw.legacy_gate_drop()
    runs = [e for e in env.host.events if e.kind == "run"]
    assert runs and {e.timeout for e in runs} == {legacy.RUN_S}
    assert legacy.RUN_S > float(xtables.WAIT[1]), "срок программы не дольше ожидания замка xtables"
    assert legacy.BUDGET_S > 0
    assert gate.APPLY + legacy.BUDGET_S + legacy.RUN_S < timeouts.CLASS_MS["apply"] / 1000, \
        "замок модуля, работа и последняя программа не укладываются в класс операции"


def test_work_longer_than_its_budget_is_refused_and_the_repeat_goes_on(monkeypatch):
    """Каждая программа — у края замка xtables: суммарно дольше класса операции.
    Снятие останавливается отказом (успевает уйти ответом), повтор продолжает."""
    env = Env(jumps=(5, 0), chain=True)
    now = [1000.0]
    real = env.kernel.unhook

    def slow(argv, stdin):
        now[0] += legacy.BUDGET_S / 2 + 1
        return real(argv, stdin)
    env.host.on((*IPT, "-D", "INPUT"), slow)
    monkeypatch.setattr(legacy.time, "monotonic", lambda: now[0])
    err = _refusal(env.fw.legacy_gate_drop)
    assert (err.name, err.data) == ("failed", {"cmd": "iptables", "why": "timeout"}), err
    assert 0 < env.kernel.jumps["INPUT"] < 5
    env.host.on((*IPT, "-D", "INPUT"), real)
    assert env.fw.legacy_gate_drop() is True and env.kernel.chain is False


def test_two_removals_at_once_wait_for_each_other():
    """Замок модуля: второй вызов ждёт первого, а не снимает ту же цепочку наперегонки."""
    env = Env(jumps=(1, 0), chain=True)
    inside, release = threading.Event(), threading.Event()
    real = env.kernel.flush
    order = []

    def held(argv, stdin):
        if not inside.is_set():
            inside.set()
            assert release.wait(5)
        return real(argv, stdin)
    env.host.on((*IPT, "-F"), held)
    first = threading.Thread(target=lambda: order.append(("first", env.fw.legacy_gate_drop())))
    first.start()
    assert inside.wait(5)
    stub, _ = env.client()
    second = threading.Thread(target=lambda: order.append(("second", stub.legacy_gate_drop())))
    second.start()
    time.sleep(0.05)
    assert order == [], "второй вызов не ждал первого"
    release.set()
    first.join(5)
    second.join(5)
    assert order == [("first", True), ("second", False)], order


# ── формы параметров и допуск ───────────────────────────────────────────────

def test_the_gate_removal_takes_no_arguments():
    env = Env(jumps=(1, 1), chain=True)
    for params in ({"ifaces": ["awg0"]}, {"chain": "INPUT"}):
        with pytest.raises(RemoteError) as ei:
            env.ip.call("fw.legacy_gate_drop", params)
        assert ei.value.name == "invalid", (params, ei.value)
    assert env.host.events == [] and env.kernel.chain is True


@pytest.mark.parametrize("cls", ["guest", "cli", "open"])
@pytest.mark.parametrize("method, params", [("fw.legacy_gate_drop", {}),
                                            ("iface.postup_drop", {"iface": "awg0", "marker": CHAIN})])
def test_other_classes_have_none_of_these_operations(cls, method, params):
    env = Env(jumps=(1, 1), chain=True)
    env.client(cls)
    with pytest.raises(RemoteError) as ei:
        env.ip.call(method, params)
    assert ei.value.name == "unknown_op" and ei.value.data.get("op") == method, ei.value
    assert env.host.events == [] and env.awg.text() == CONF


# ── iface.postup_drop: строки стража в конфиге ──────────────────────────────

def test_only_the_guard_lines_leave_the_config_and_the_previous_text_is_kept_beside():
    env = Env()
    assert env.iface.postup_drop("awg0", CHAIN) is True
    assert env.awg.text() == CLEAN
    assert KEEP_LINE in env.awg.text() and f"PostDown = iptables -D INPUT -j {CHAIN}\n" in env.awg.text(), \
        "чужой PostUp или строка другого вида снята"
    assert [(e.path, e.mode) for e in env.writes()] == [(env.awg.path() + ".bak", 0o600), (env.awg.path(), 0o600)]
    assert env.writes()[0].data == CONF.encode(), "рядом — не прежний текст"
    assert env.host.commands() == [], "правка строки PostUp позвала программу: ядро она не трогает"


def test_a_clean_config_is_not_written():
    env = Env()
    env.awg.put("awg0", CLEAN)
    assert env.iface.postup_drop("awg0", CHAIN) is False
    assert env.host.events == []
    assert env.iface.postup_drop("awg0", CHAIN) is False


def test_the_rest_of_the_text_stays_byte_for_byte():
    env = Env()
    odd = CONF.replace("\n", "\r\n") + "# хвост без перевода строки"
    env.awg.put("awg0", odd)
    assert env.iface.postup_drop("awg0", CHAIN) is True
    want = (CLEAN.replace("\n", "\r\n") + "# хвост без перевода строки")
    assert env.awg.text() == want


def test_the_private_key_is_in_no_answer_and_no_refusal():
    env = Env()
    assert PRIV not in repr(env.iface.postup_drop("awg0", CHAIN))
    assert PRIV not in repr(_refusal(env.iface.postup_drop, "awg9", CHAIN).data)


@pytest.mark.parametrize("marker", ["PostUp", "iptables", "", "FORWARD", CHAIN.lower(), CHAIN + "\n", "x" * 33])
def test_a_marker_out_of_the_closed_list_never_reaches_the_host(marker):
    """Слово от соседа меткой не становится: иначе той же командой снимались бы
    любые строки `PostUp` сервера — маскарад и пересылка."""
    env = Env()
    assert marker not in POSTUP_MARKERS and POSTUP_MARKERS == {CHAIN}
    with pytest.raises(RemoteError) as ei:
        env.ip.call("iface.postup_drop", {"iface": "awg0", "marker": marker})
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == [] and env.awg.text() == CONF


@pytest.mark.parametrize("params", [{"iface": "awg0"}, {"marker": CHAIN}, {"iface": "awg0", "marker": 7},
                                    {"iface": "../awg0", "marker": CHAIN}, {"iface": "awg 0", "marker": CHAIN},
                                    {"iface": "awg0", "marker": CHAIN, "path": "/etc/passwd"}])
def test_arguments_out_of_the_contract_never_reach_the_host(params):
    env = Env()
    with pytest.raises(RemoteError) as ei:
        env.ip.call("iface.postup_drop", params)
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == [] and env.awg.text() == CONF


def test_an_interface_without_a_config_is_invalid_unknown():
    env = Env()
    err = _refusal(env.iface.postup_drop, "awg9", CHAIN)
    assert (err.name, err.data) == ("invalid", {"path": "iface", "why": "unknown"}), err
    assert env.host.events == []


def test_a_config_that_cannot_be_read_is_failed_read():
    env = Env()

    def broken(path, **kw):
        raise PermissionError(13, "Permission denied", path)
    env.host.read = broken
    err = _refusal(env.iface.postup_drop, "awg0", CHAIN)
    assert (err.name, err.data) == ("failed", {"why": "read"}), err
    assert env.host.events == []


def test_the_removal_and_peer_changes_share_the_lock_of_the_interface():
    """Снятие строк переписывает конфиг целиком, а пиров в тот же файл кладёт
    правка пиров. Пир, добавленный между чтением и записью, обязан уцелеть:
    иначе устройство получило конфиг, а пира на сервере нет."""
    env = Env()
    real = env.host.read

    def slow(path, **kw):
        data = real(path, **kw)
        time.sleep(0.002)                                  # окно между чтением файла и записью
        return data
    env.host.read = slow
    keys = [wgkey(f"N{i:03d}") for i in range(12)]
    jobs = [("peer", i, k) for i, k in enumerate(keys)] + [("gate", 0, "")]
    errors = []
    start = threading.Barrier(len(jobs), timeout=10)

    def worker(kind, i, value):
        try:
            _, stub = env.client()
            start.wait()
            if kind == "gate":
                stub.postup_drop("awg0", CHAIN)
            else:
                stub.peer_put("awg0", Peer(value, None, (f"10.9.1.{150 + i}/32",)))
        except Exception as e:                             # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=worker, args=j) for j in jobs]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert not any(t.is_alive() for t in ts), "поток не закончил в срок"
    assert errors == [], errors
    text = env.awg.text()
    assert [k for k in keys if k not in text] == [], "пир, добавленный во время снятия строк, потерян"
    assert GUARD_LINE not in text and KEEP_LINE in text


# ── фасад агента: обе команды, отказ — не «снимать нечего» ──────────────────

@pytest.fixture
def host(core_inproc, monkeypatch):
    """Сервер с интерфейсом awg1 (страж в конфиге) и прежними воротами в ядре."""
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg1")
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"агент запустил программу сам: {a}"))
    monkeypatch.setattr(awg, "write_file", lambda *a, **k: pytest.fail("агент правит конфиг интерфейса сам"))
    core_inproc.conf = core_inproc.awg().put("awg1", CONF)
    core_inproc.gate = GateKernel(core_inproc.host, jumps=(1, 1), chain=True, other=core_inproc.kernel.ipt_del)
    return core_inproc


def test_the_facade_removes_the_guard_lines_and_the_chain_through_core(host):
    assert awg.remove_legacy_ssh_gate() is True
    assert host.calls == ["iface.postup_drop", "fw.legacy_gate_drop"], host.calls
    assert host.conf.text("awg1") == CLEAN
    assert host.gate.chain is False and host.gate.jumps == {"INPUT": 0, "FORWARD": 0}


def test_the_facade_is_a_noop_when_clean(host):
    host.conf.put("awg1", CLEAN)
    host.gate.chain, host.gate.jumps = False, {"INPUT": 0, "FORWARD": 0}
    n = len([e for e in host.host.events if e.kind == "write"])
    assert awg.remove_legacy_ssh_gate() is False
    assert len([e for e in host.host.events if e.kind == "write"]) == n, "нечего писать"


@pytest.mark.parametrize("conf, chain", [(CONF, False), (CLEAN, True)], ids=["only-lines", "only-chain"])
def test_either_half_alone_counts_as_removed(host, conf, chain):
    host.conf.put("awg1", conf)
    host.gate.chain = chain
    if not chain:
        host.gate.jumps = {"INPUT": 0, "FORWARD": 0}
    assert awg.remove_legacy_ssh_gate() is True


def test_the_migration_interface_is_cleaned_too_and_may_be_absent(host, monkeypatch):
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg2")
    assert awg.remove_legacy_ssh_gate() is True, "интерфейса переезда нет — это не отказ"
    assert host.calls == ["iface.postup_drop", "iface.postup_drop", "fw.legacy_gate_drop"], host.calls
    host.conf.put("awg2", CONF)
    assert awg.remove_legacy_ssh_gate() is True
    assert host.conf.text("awg2") == CLEAN


def test_the_write_is_marked_as_our_own_for_the_watchdog(host):
    """Конфиг правит core, но для вотчдога это запись бота: иначе он принял бы
    её за внешнюю правку и пошёл сверять пиров."""
    seen = []
    real = host.call

    def call(method, *a, **k):
        seen.append((method, awg.is_writing()))
        return real(method, *a, **k)
    host.call = call
    before = awg.last_self_write()
    awg.remove_legacy_ssh_gate()
    assert ("iface.postup_drop", True) in seen, seen
    assert awg.last_self_write() >= before and not awg.is_writing()


@pytest.mark.parametrize("where", [("-D", "INPUT"), ("-F",)], ids=["unhook", "flush"])
def test_a_held_xtables_lock_is_awg_error_so_the_caller_retries(host, where):
    host.host.on((*IPT, *where), LOCKED)
    with pytest.raises(awg.AwgError) as ei:
        awg.remove_legacy_ssh_gate()
    assert "служба хоста занята (xtables)" in str(ei.value) and "core" not in str(ei.value), ei.value
    assert host.gate.chain is True


class _Refusing:
    def __init__(self, name, data, only=None):
        self.name, self.data, self.only, self.calls = name, data, only, []

    def call(self, method, *a, **k):
        self.calls.append(method)
        if self.only is None or method == self.only:
            raise RemoteError(self.name, self.data, via="core")
        return False, []


@pytest.mark.parametrize("name, data", [("unavailable", {"why": "absent"}), ("timeout", {"op": "iface.postup_drop"}),
                                        ("busy", {"why": "lock", "what": "iface", "seconds": 15}),
                                        ("failed", {"why": "read"}),
                                        ("invalid", {"path": "marker", "why": "unknown"})])
@pytest.mark.parametrize("only", ["iface.postup_drop", "fw.legacy_gate_drop"])
def test_a_refusal_of_core_is_awg_error_not_nothing_to_remove(host, name, data, only):
    """«Не снято» — не «снимать нечего»: вызывающий по `AwgError` флага базы не
    ставит и повторяет на следующем старте."""
    coreclient.use(_Refusing(name, data, only))
    try:
        with pytest.raises(awg.AwgError) as ei:
            awg.remove_legacy_ssh_gate()
    finally:
        coreclient.use(host)
    assert "служба хоста" in str(ei.value) and "core" not in str(ei.value), ei.value


def test_an_unknown_interface_is_skipped_but_any_other_invalid_is_not(host):
    refusing = _Refusing("invalid", {"path": "iface", "why": "unknown"}, "iface.postup_drop")
    coreclient.use(refusing)
    try:
        assert awg.remove_legacy_ssh_gate() is False
    finally:
        coreclient.use(host)
    assert refusing.calls == ["iface.postup_drop", "fw.legacy_gate_drop"], "цепочка не снималась"


def test_the_guest_never_reaches_core_and_runs_nothing(host, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(zonexec, "_spawn", lambda *a, **k: pytest.fail("гость запустил программу"))
    with pytest.raises(awg.AwgError) as ei:
        awg.remove_legacy_ssh_gate()
    assert "гостевой экземпляр" in str(ei.value)
    assert host.calls == [] and host.conf.text("awg1") == CONF and host.gate.chain is True


def test_the_service_keeps_the_flag_unset_until_the_removal_succeeds(host, monkeypatch):
    """Разово на старте под флагом базы: отказ — предупреждение и повтор на
    следующем старте, успех (и «снимать нечего») — флаг."""
    from awgbot.domain.services import firewall as fw_service
    from awgbot.infra import nftguard

    class Db:
        def __init__(self):
            self.state = {}

        def get_state(self, key):
            return self.state.get(key)

        def set_state(self, key, value):
            self.state[key] = value

    class Svc:
        db = Db()
        retire = next(v for k, v in vars(fw_service.FirewallMixin).items() if k.startswith("retire_legacy"))
    svc = Svc()
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    host.host.on((*IPT, "-F"), LOCKED)
    svc.retire()
    assert svc.db.state == {}, "флаг поставлен при занятом замке xtables — ворота остались бы навсегда"
    host.host.on((*IPT, "-F"), host.gate.flush)
    svc.retire()
    assert list(svc.db.state.values()) == ["1"] and host.gate.chain is False
    n = len(host.calls)
    svc.retire()
    assert len(host.calls) == n, "под флагом снятие позвано снова"
