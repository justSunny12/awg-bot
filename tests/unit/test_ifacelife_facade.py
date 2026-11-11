"""Фасады агента над новыми операциями службы хоста: рождение и уход
интерфейса сервера (`infra/ifacelife.py`: `iface.define` заданием,
`iface.retire`) и интерфейсы внутри зоны резерва (`infra/rsvzonenet.py`:
`zone.iface_show`, `zone.link_del`).

Хост — подставной (`core_inproc`): скрипт и программы — его ответы; задание
ждём по его итогу, зависшее — событием, а не часами.

Цена ошибки:
- отказ скрипта вышел успехом — в app.yaml записан интерфейс, которого нет;
- отказ службы хоста вышел не своим исключением — вызывающий ловит только
  его: финал переезда падает на полпути, такт учёта трафика — тоже;
- «не прочитан» вернулся пустым списком — вызывающий сложит ноль;
- слово `core` дошло до человека; «повтори позже» сказано там, где повтор
  не поможет;
- гостевой экземпляр дошёл до службы хоста — правит интерфейсы самого хоста;
- опрос задания без общего предела держит соединение со службой хоста вечно.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.common import config
from awgbot.core.iface import life as L
from awgbot.core.os.host import Done
from awgbot.infra import coreclient, ifacelife, rsvzone, rsvzonenet
from awgbot.proto.errors import ApiError, RemoteError
from tests.corekit import SCRIPTS, wgkey

pytestmark = pytest.mark.unit

INIT = SCRIPTS + L.SCRIPT
OUT = "AWG_IF=awg1\nLISTEN_PORT=443\nCREATED=1\n"
CONF = "[Interface]\nAddress = 10.9.1.1/24\n"


def _refusing(monkeypatch, group, name, data):
    def refuse():
        raise RemoteError(name, data, via="core")
    monkeypatch.setattr(coreclient, group, refuse)


# ── define ───────────────────────────────────────────────────────────────────

def test_define_waits_for_the_job_and_returns_the_script_output(core_inproc):
    core_inproc.host.on((INIT,), Done(0, OUT, "[awg-server] создан\n"))
    out = ifacelife.define("awg1", "10.9.1", 443)
    assert "LISTEN_PORT=443" in out.splitlines()
    assert core_inproc.calls[0] == "iface.define" and set(core_inproc.calls[1:]) == {"job.wait"}
    (run,) = [e for e in core_inproc.host.events if e.kind == "run" and e.argv[0] == INIT]
    assert run.env["AWG_IF"] == "awg1" and run.env["SUBNET_PREFIX"] == "10.9.1" and run.env["LISTEN_PORT"] == "443"


def test_a_failed_script_is_its_own_error_with_the_whole_output(core_inproc):
    core_inproc.host.on((INIT,), Done(1, "", "шаг 1\n[awg-server:ОШИБКА] модуль amneziawg не грузится\n"))
    with pytest.raises(ifacelife.ScriptFailed) as ei:
        ifacelife.define("awg1", "10.9.1", None)
    assert str(ei.value).splitlines() == ["шаг 1", "[awg-server:ОШИБКА] модуль amneziawg не грузится"]


def test_a_script_past_its_deadline_says_so(core_inproc):
    core_inproc.host.on((INIT,), ApiError("failed", {"cmd": L.SCRIPT, "why": "timeout", "tail": ""}))
    with pytest.raises(ifacelife.ScriptFailed, match="не отработал за 180 с"):
        ifacelife.define("awg1", "10.9.1", None)


def test_a_job_that_never_ends_is_given_up_after_the_total(core_inproc, monkeypatch):
    """Общий предел опроса: зависшее задание не держит вызывающего и соединение
    со службой хоста без конца (само задание этим не снимается)."""
    entered, release = threading.Event(), threading.Event()

    def stuck(argv, stdin):
        entered.set()
        assert release.wait(60), "тест не отпустил задание"
        return Done(0, OUT, "")
    core_inproc.host.on((INIT,), stuck)
    monkeypatch.setattr(ifacelife, "DEFINE_TOTAL_S", 0)
    monkeypatch.setattr(ifacelife, "JOB_POLL_S", 0)
    try:
        with pytest.raises(ifacelife.IfaceLifeError, match="задание не закончилось") as ei:
            ifacelife.define("awg1", "10.9.1", None)
        assert not isinstance(ei.value, ifacelife.ScriptFailed) and entered.wait(60)
    finally:
        release.set()


@pytest.mark.parametrize("name, data, tail", [
    ("unavailable", {"why": "absent"}, "служба хоста отказала (unavailable, absent) — повтори позже"),
    ("unavailable", {"why": "connect", "os": "ECONNREFUSED"},
     "служба хоста отказала (unavailable, connect, ECONNREFUSED) — повтори позже"),
    ("busy", {"why": "job", "kind": "ifdefine"}, "служба хоста занята (job) — повтори позже"),
    ("unavailable", {"why": "scripts"}, "служба хоста отказала (unavailable, scripts)"),
    ("invalid", {"path": "subnet_prefix", "why": "shape"}, "служба хоста отказала (invalid, shape) — subnet_prefix"),
    ("timeout", {}, "служба хоста отказала (timeout)")])
def test_a_refusal_of_the_host_service_is_said_in_words(monkeypatch, name, data, tail):
    _refusing(monkeypatch, "iface", name, data)
    for call in (lambda: ifacelife.define("awg1", "10.9.1", None), lambda: ifacelife.retire("awg1")):
        with pytest.raises(ifacelife.IfaceLifeError) as ei:
            call()
        assert str(ei.value) == f"интерфейс awg1: {tail}" and "core" not in str(ei.value)
        assert not isinstance(ei.value, ifacelife.ScriptFailed)


def test_a_value_the_contract_does_not_take_is_the_same_error(core_inproc):
    for call in (lambda: ifacelife.define("awg1; reboot", "10.9.1", None), lambda: ifacelife.define("awg1", "10.9.1", 70000),
                 lambda: ifacelife.retire("../awg1")):
        with pytest.raises(ifacelife.IfaceLifeError):
            call()
    assert core_inproc.host.events == []


# ── retire ───────────────────────────────────────────────────────────────────

def test_retire_says_whether_the_interface_was_up(core_inproc):
    awg = core_inproc.awg().put("awg1", CONF).put("awg2", CONF, up=False)
    assert ifacelife.retire("awg1") is True and ifacelife.retire("awg2") is False
    assert "awg1" not in awg.kernel
    assert [c for c in core_inproc.host.commands() if c[0] == "systemctl"] == [
        ("systemctl", "stop", "awg-quick@awg1"), ("systemctl", "disable", "awg-quick@awg1"),
        ("systemctl", "stop", "awg-quick@awg2"), ("systemctl", "disable", "awg-quick@awg2")]


def test_a_failed_step_names_the_program_and_its_words(core_inproc):
    core_inproc.awg().put("awg1", CONF)
    core_inproc.host.on(("systemctl", "disable"), Done(1, "", "Failed to disable unit: Access denied\n"))
    with pytest.raises(ifacelife.IfaceLifeError) as ei:
        ifacelife.retire("awg1")
    assert str(ei.value) == ("интерфейс awg1: служба хоста отказала (failed, disable) — "
                             "systemctl: Failed to disable unit: Access denied")


# ── интерфейсы внутри зоны ───────────────────────────────────────────────────

def test_zone_peers_come_with_counters_and_allowed_addresses(core_inproc):
    core_inproc.zonenet.put("awglink", ("GW", "0.0.0.0/0", 700, 900))
    (peer,) = rsvzonenet.peers("awglink")
    assert (peer.pub, peer.rx, peer.tx, tuple(peer.allowed)) == (wgkey("GW"), 700, 900, ("0.0.0.0/0",))


@pytest.mark.parametrize("prep, code, why", [
    (lambda net: None, "failed", ""),                                              # интерфейса в зоне нет
    (lambda net: setattr(net, "fail", ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""})), "failed", "timeout"),
    (lambda net: setattr(net, "fail", ApiError("unavailable", {"cmd": "ip"})), "unavailable", "")],
    ids=["absent", "hang", "no-ip"])
def test_unread_zone_peers_are_an_error_with_the_refusal_named(core_inproc, prep, code, why):
    """Отказ — исключением с именем и причиной: вызывающий отличает «программа
    сказала нет» от «не дозвались» и ни то, ни другое не принимает за пустой
    список."""
    prep(core_inproc.zonenet)
    with pytest.raises(rsvzone.ZoneError) as ei:
        rsvzonenet.peers("awglink")
    assert (ei.value.code, ei.value.why) == (code, why) and "core" not in str(ei.value)


def test_a_name_from_outside_the_zone_is_refused(core_inproc):
    for call in (lambda: rsvzonenet.peers("eth0"), lambda: rsvzonenet.link_del("awg0"), lambda: rsvzonenet.peers("a b")):
        with pytest.raises(rsvzone.ZoneError):
            call()
    assert core_inproc.host.events == []


def test_the_link_removal_tells_gone_from_failed(core_inproc):
    net = core_inproc.zonenet.put("awglink").put("awglink2")
    net.stuck.add("awglink2")
    assert rsvzonenet.link_del("awglink") is True and rsvzonenet.link_del("awglink") is False
    with pytest.raises(rsvzone.ZoneError) as ei:
        rsvzonenet.link_del("awglink2")
    assert (ei.value.code, ei.value.why) == ("failed", "link_del")


def test_a_silent_host_service_is_a_zone_error(monkeypatch):
    _refusing(monkeypatch, "zone", "unavailable", {"why": "absent"})
    for call in (lambda: rsvzonenet.peers("awglink"), lambda: rsvzonenet.link_del("awglink")):
        with pytest.raises(rsvzone.ZoneError) as ei:
            call()
        assert (ei.value.code, ei.value.why) == ("unavailable", "absent")


# ── гостевой экземпляр ───────────────────────────────────────────────────────

def test_the_guest_instance_is_refused_before_the_host_service(core_inproc, monkeypatch):
    """Гость работает от того же пользователя: дойди он до службы хоста — та
    приняла бы его за бота хоста."""
    asked = []
    monkeypatch.setattr(config, "GUEST", True)
    for group in ("iface", "zone", "job"):
        monkeypatch.setattr(coreclient, group, lambda group=group: asked.append(group) or (_ for _ in ()).throw(AssertionError))
    for call in (lambda: ifacelife.define("awg1", "10.9.1", 443), lambda: ifacelife.retire("awg1")):
        with pytest.raises(ifacelife.IfaceLifeError, match="гостевой экземпляр"):
            call()
    for call in (lambda: rsvzonenet.peers("awglink"), lambda: rsvzonenet.link_del("awglink")):
        with pytest.raises(rsvzone.ZoneError, match="гостевой экземпляр"):
            call()
    assert asked == [] and core_inproc.calls == [] and core_inproc.host.events == []
