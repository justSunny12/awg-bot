"""Порт sshd у агента (infra/sshd): фасад поверх core (`host.*`) — чтения,
перевод отказов в `SshdError`, смена порта заданием с опросом итога, гость.

Сами программы и файлы — у core (tests/unit/test_core_host_sshd.py); здесь
core — в том же процессе над подставным хостом (`core_inproc`, `SshdHost`).

Цена ошибки:
- отказ core у чтения принят за пустой ответ — «sshd не слушает», «владельца
  у конфига нет»: фильтр уходит с порта, порт меняют в чужом файле;
- причина отказа смены порта дошла до человека не теми словами или не дошла;
- фасад перестал ждать задание и молча счёл порт сменённым;
- гостевой экземпляр дошёл до core хоста.
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.core.host import sshd as core_sshd
from awgbot.core.host.model import OUR_HEAD, PORT_PUT_S
from awgbot.core.os.host import Done
from awgbot.infra import coreclient, sshd
from awgbot.proto.errors import ApiError, RemoteError
from tests.corekit import SSHD_DROPINS, SSHD_MAIN, File, SshdHost

pytestmark = pytest.mark.unit

READS = [lambda: sshd.port_busy(2222), sshd.effective_ports, sshd.listening_ports, sshd.owner, sshd.omv_firewall_rules]


@pytest.fixture()
def core(core_inproc, monkeypatch):
    """Core прежнего процесса (LocalCore) с sshd на подставном хосте; опрос задания — без ожидания."""
    core_inproc.sshd = SshdHost(core_inproc.host)
    monkeypatch.setattr(sshd, "JOB_POLL_S", 0)
    monkeypatch.setattr(core_sshd, "LISTEN_WAIT_S", 0.0)
    return core_inproc


def _snap(core):
    return {p: (f.data, f.mode) for p, f in core.host.files.items()}


# ── чистое ───────────────────────────────────────────────────────────────────

def test_valid_port_is_the_tcp_range():
    assert sshd.valid_port(1) and sshd.valid_port(65535) and sshd.valid_port("22")
    assert not sshd.valid_port(0) and not sshd.valid_port(65536)


def test_the_facade_starts_no_processes_and_shows_the_head_core_writes():
    src = Path(sshd.__file__).read_text(encoding="utf-8")
    assert "subprocess" not in src and "os.system" not in src and "open(" not in src
    assert sshd.OUR_HEAD is OUR_HEAD


# ── чтения ───────────────────────────────────────────────────────────────────

def test_the_readings_come_from_core_in_the_old_shapes(core):
    core.sshd.busy = {8443: "nginx", 5353: ""}
    assert (sshd.port_busy(8443), sshd.port_busy(5353), sshd.port_busy(2223)) == ("nginx", "?", "")
    assert sshd.effective_ports() == [22] and sshd.listening_ports() == [22]
    assert isinstance(sshd.listening_ports(), list)
    assert sshd.omv_firewall_rules() == 0, "не OMV — правил нет, и это не отказ"
    assert core.calls == ["host.port_busy"] * 3 + ["host.sshd_effective"] + ["host.sshd_listening"] * 2 + [
        "host.omv_firewall_rules"]


def test_the_owner_is_the_old_class_built_from_the_core_answer(core):
    o = sshd.owner()
    assert isinstance(o, sshd.SshdOwner) and not o and o == sshd.SshdOwner()
    core.sshd.put("10-ansible.conf", "# Ansible managed: do not edit\nPort 2200\n")
    o = sshd.owner()
    assert o and (o.kind, o.where, o.port, o.detail, o.files) == (
        "generator", "", None, "Ansible managed: do not edit", [f"{SSHD_DROPINS}/10-ansible.conf"])
    core.host.files[core_sshd.OMV_CONFIG] = File(b"<config/>", 0o600)
    core.sshd.omv = {"conf.service.ssh": {"port": 2222}, "conf.system.network.iptables.rule": [{}, {}, {}]}
    o = sshd.owner()
    assert (o.kind, o.port, o.files) == ("omv", 2222, [SSHD_MAIN]) and "Службы → SSH" in o.where
    assert sshd.omv_firewall_rules() == 3


def test_a_program_that_refuses_is_an_error_with_its_name_and_tail_not_an_empty_answer(core):
    core.host.on(("ss",), Done(1, "", "Cannot open netlink socket\n"))
    with pytest.raises(sshd.SshdError) as ei:
        sshd.listening_ports()
    assert str(ei.value) == "порты sshd: служба хоста отказала (failed) — ss: Cannot open netlink socket"
    with pytest.raises(sshd.SshdError, match=r"проверка порта: служба хоста отказала \(failed\) — ss"):
        sshd.port_busy(2222)
    core.host.on(("sshd", "-T"), ApiError("failed", {"cmd": "sshd", "why": "timeout", "tail": ""}))
    with pytest.raises(sshd.SshdError) as ei:
        sshd.effective_ports()
    assert str(ei.value) == "порты sshd в конфиге: служба хоста отказала (failed, timeout) — sshd"
    core.host.on(("ss",), ApiError("unavailable", {"cmd": "ss"}))
    with pytest.raises(sshd.SshdError, match=r"служба хоста отказала \(unavailable\) — ss"):
        sshd.listening_ports()


class _Refusing:
    """Core, который отказывает любому вызову названным отказом."""

    def __init__(self, error):
        self.error = error

    def __getattr__(self, name):
        def call(*a, **k):
            raise self.error
        return call


@pytest.mark.parametrize("error, words", [
    (RemoteError("busy", {"why": "pool"}, via="core"), "служба хоста занята (pool)"),
    (RemoteError("unavailable", {}, via="core"), "служба хоста отказала (unavailable)"),
    (RemoteError("timeout", {}, via="core"), "служба хоста отказала (timeout)")])
def test_a_core_that_does_not_answer_is_an_error_at_every_reading_and_at_the_change(monkeypatch, error, words):
    """Недоступна, занята, срок вышел — «не узнать», а не «не слушает» и не «владельца нет»."""
    monkeypatch.setattr(coreclient, "host", lambda: _Refusing(error))
    for read in READS:
        with pytest.raises(sshd.SshdError) as ei:
            read()
        assert str(ei.value).endswith(words) and "core" not in str(ei.value), ei.value
    with pytest.raises(sshd.SshdError) as ei:
        sshd.set_port(2222)
    assert str(ei.value) == f"смена порта sshd: {words}"


# ── смена порта ──────────────────────────────────────────────────────────────

def test_set_port_asks_core_waits_for_the_job_and_returns_the_log_lines(core):
    assert sshd.set_port(2222) == [f"{SSHD_MAIN}: Port 2222", "sshd слушает 2222"]
    assert core.sshd.text() == OUR_HEAD + "Include /etc/ssh/sshd_config.d/*.conf\nPort 2222\n"
    assert core.calls[0] == "host.sshd_port_put" and set(core.calls[1:]) == {"job.wait"}
    assert sshd.listening_ports() == [2222]


def test_set_port_waits_for_the_job_by_polling(core):
    go = threading.Event()
    real = core.sshd._check
    core.host.on(("sshd", "-t"), lambda argv, stdin: (go.wait(5), real(argv, stdin))[1])
    threading.Timer(0.3, go.set).start()
    assert sshd.set_port(2222)[-1] == "sshd слушает 2222"
    assert core.calls.count("job.wait") > 1, core.calls


@pytest.mark.parametrize("breaker, text", [
    (lambda c: setattr(c.sshd, "check_ok", False), "sshd -t: Bad configuration option"),
    (lambda c: setattr(c.sshd, "effective", [2222, 22]),
     "sshd применил бы порты 2222, 22, а не 2222 — в конфиге есть что-то, чего я не понял; поправь руками"),
    (lambda c: c.sshd.put("50-listen.conf", "ListenAddress 0.0.0.0:22\n"),
     f"в {SSHD_DROPINS}/50-listen.conf порт задан через ListenAddress — поправь руками"),
    (lambda c: setattr(c.sshd, "fail_restart", 1), "systemctl restart ssh.service: Job for ssh.service failed."),
    (lambda c: setattr(c.sshd, "silent", True), "после перезапуска порт 2222 никто не слушает — вернул как было"),
    (lambda c: c.host.on(("sshd", "-t"), ApiError("unavailable", {"cmd": "sshd"})), "sshd: программы нет на хосте"),
], ids=["sshd -t", "sshd -T", "ListenAddress", "restart", "silent", "no sshd"])
def test_a_refused_change_raises_the_reason_as_core_worded_it_and_the_files_are_as_they_were(core, breaker, text):
    breaker(core)
    before = _snap(core)
    with pytest.raises(sshd.SshdError) as ei:
        sshd.set_port(2222)
    assert str(ei.value) == text
    assert _snap(core) == before


def test_a_job_that_broke_is_an_error_in_the_common_words(core):
    core.host.on(("sshd", "-T"), RuntimeError("пропал"))
    before = _snap(core)
    with pytest.raises(sshd.SshdError) as ei:
        sshd.set_port(2222)
    assert str(ei.value) == "смена порта sshd: служба хоста отказала (error, пропал)"
    assert _snap(core) == before


def test_set_port_stops_polling_a_job_that_never_ends(core, monkeypatch):
    """У опроса общий предел — потолок задания с запасом: дольше фасад не ждёт
    и порт сменённым не считает."""
    monkeypatch.setattr(sshd, "JOB_SLACK_S", -PORT_PUT_S)
    go = threading.Event()
    real = core.sshd._check
    core.host.on(("sshd", "-t"), lambda argv, stdin: (go.wait(5), real(argv, stdin))[1])
    try:
        with pytest.raises(sshd.SshdError, match="смена порта sshd: служба хоста не закончила за 0 с"):
            sshd.set_port(2222)
        assert core.calls.count("job.wait") == 1, core.calls
    finally:
        go.set()


def test_a_change_that_is_already_running_is_named_busy(core):
    go = threading.Event()
    real = core.sshd._check
    core.host.on(("sshd", "-t"), lambda argv, stdin: (go.wait(5), real(argv, stdin))[1])
    held = coreclient.host().sshd_port_put(2200)
    try:
        with pytest.raises(sshd.SshdError) as ei:
            sshd.set_port(2222)
        assert str(ei.value) == "порт sshd уже меняется — повтори позже"
    finally:
        go.set()
    assert coreclient.job().wait(held.job, 5).ok


@pytest.mark.parametrize("bad", [0, 70000, -5])
def test_out_of_range_port_is_refused_without_touching_anything(core, bad):
    with pytest.raises(sshd.SshdError, match=f"порт {bad} вне диапазона 1–65535"):
        sshd.set_port(bad)
    assert core.calls == [] and core.host.events == []


# ── гость ────────────────────────────────────────────────────────────────────

def test_the_guest_instance_never_reaches_core(core, monkeypatch):
    """Гостевой экземпляр sshd хоста не трогает: любой вызов — отказ словами, до core не доходит."""
    monkeypatch.setattr(config, "GUEST", True)
    for call in READS + [lambda: sshd.set_port(2222)]:
        with pytest.raises(sshd.SshdError) as ei:
            call()
        assert str(ei.value) == sshd.GUEST_REFUSED
    assert core.calls == [] and core.host.events == []
    assert sshd.valid_port(22), "чистая проверка формы у гостя работает"
