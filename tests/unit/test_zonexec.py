"""Исполнитель команд гостевого экземпляра в его зоне (`awgbot/infra/zonexec.py`).

Все программы гостя идут через один исполнитель: только в гостевом экземпляре,
только программы закрытого перечня и только с их аргументами; перевод
отсутствия программы, срока и кода возврата — в ошибки слоя вызывающего его
прежними словами. Каждая прежняя команда гостя — та же программа, те же
аргументы, тот же срок и тот же stdin, что до переезда на исполнитель (таблица
`CALLS` ниже).

Цена ошибки: случайный вызов на хосте, запустивший программу мимо службы
хоста, — правка хоста не тем процессом; программа вне перечня (`systemctl`,
оболочка) у процесса с правами root в зоне — путь мимо песочницы юнита; иной
срок или иной перевод отказа — гость ждёт программу дольше прежнего или
принимает её отсутствие за другой исход.
"""
from __future__ import annotations

import subprocess

import pytest

from awgbot.common import config
from awgbot.infra import awg, zonexec
from awgbot.infra.awg import blocks_zone
from awgbot.infra.routing import base, inzone
from tests.zonekit import ZoneRuns

pytestmark = pytest.mark.unit

KEY = "A" * 43 + "="


def _errors():
    return zonexec.Errors(missing=lambda a, e: LookupError(f"missing {a[0]}"),
                          timeout=lambda a: TimeoutError(f"late {a[0]}"),
                          failed=lambda a, err: ValueError(f"failed {a[0]}: {err}"))


# ── отказы исполнителя ──────────────────────────────────────────────────────
@pytest.mark.parametrize("argv", [["systemctl", "restart", "awg-bot-guest-dns.service"], ["sh", "-c", "id"],
                                  ["cat", "/etc/awg-bot/env"], ["cp", "a", "b"], ["systemd-run", "id"],
                                  ["busctl", "list"], ["/usr/bin/ip", "link"], [""], []])
def test_a_program_off_the_list_is_refused_before_any_launch(monkeypatch, argv):
    zone = ZoneRuns(monkeypatch)
    with pytest.raises(zonexec.Refused) as refused:
        zonexec.run(argv, timeout=5)
    assert zone.runs == []
    # программа названа именем, а не перечнем аргументов в скобках и кавычках
    said = str(refused.value)
    assert "[" not in said and "'" not in said, said
    assert said.endswith(argv[0]) if argv and argv[0] else True, said


@pytest.mark.parametrize("argv", [["awg", "genkey"], ["awg-quick", "up", "awg0"], ["dnsmasq", "-k"],
                                  ["dnsmasq", "--test", "--conf-dir=/etc/dnsmasq.d"],
                                  ["iptables", "-w", "5", "-A", "FORWARD", "-j", "ACCEPT"],
                                  ["iptables", "-w", "5", "-F", "FORWARD"], ["iptables", "-S", "FORWARD"]])
def test_arguments_off_the_list_are_refused(monkeypatch, argv):
    zone = ZoneRuns(monkeypatch)
    with pytest.raises(zonexec.Refused):
        zonexec.run(argv, timeout=5)
    assert zone.runs == []


def test_outside_the_guest_nothing_is_launched(monkeypatch):
    zone = ZoneRuns(monkeypatch, guest=False)
    monkeypatch.setattr(config, "GUEST", False)
    with pytest.raises(zonexec.Refused):
        zonexec.run(["ip", "link", "show"], timeout=5)
    assert zone.runs == []


def test_the_list_is_closed_and_says_why():
    assert set(zonexec.PROGRAMS) == {"awg", "ip", "nft", "iptables", "ping", "dnsmasq"}
    assert all(why.strip() and callable(ok) for why, ok in zonexec.PROGRAMS.values())
    assert "systemctl" not in zonexec.PROGRAMS, "systemd хоста гостю закрыт"


# ── отказы программ и их перевод ────────────────────────────────────────────
def test_without_errors_the_refusals_stay_as_they_are(monkeypatch):
    zone = ZoneRuns(monkeypatch)
    zone.on(("ip", "-V"), FileNotFoundError(2, "ip"))
    with pytest.raises(FileNotFoundError):
        zonexec.run(["ip", "-V"], timeout=5)
    zone.on(("ip", "-V"), subprocess.TimeoutExpired(["ip"], 5))
    with pytest.raises(zonexec.Timeout):
        zonexec.run(["ip", "-V"], timeout=5)
    zone.on(("ip", "-V"), (2, b"out", b"err"))
    got = zonexec.run(["ip", "-V"], timeout=5, check=True)
    assert (got.returncode, got.stdout, got.stderr) == (2, b"out", b"err"), "без слов слоя код — вызывающему"


def test_with_errors_the_refusals_are_the_callers(monkeypatch):
    zone = ZoneRuns(monkeypatch)
    zone.on(("ip",), FileNotFoundError(2, "ip"))
    with pytest.raises(LookupError, match="missing ip"):
        zonexec.run(["ip", "-V"], timeout=5, errors=_errors())
    zone.on(("ip",), subprocess.TimeoutExpired(["ip"], 5))
    with pytest.raises(TimeoutError, match="late ip"):
        zonexec.run(["ip", "-V"], timeout=5, errors=_errors())
    zone.on(("ip",), (1, b"", b" no such device \n"))
    with pytest.raises(ValueError, match="failed ip: no such device$"):
        zonexec.run(["ip", "-V"], timeout=5, check=True, errors=_errors())
    assert zonexec.run(["ip", "-V"], timeout=5, errors=_errors()).returncode == 1, "без check код — вызывающему"


def test_other_os_errors_pass_through(monkeypatch):
    ZoneRuns(monkeypatch).on(("ip",), PermissionError(13, "ip"))
    with pytest.raises(PermissionError):
        zonexec.run(["ip", "-V"], timeout=5, errors=_errors())


@pytest.mark.parametrize("words, missing, late, failed", [
    (awg.seam.ZONE, awg.AwgError, awg.AwgError, awg.AwgError),
    (base.ZONE, base.RoutingUnavailable, base.RoutingError, base.RoutingError),
], ids=["awg", "routing"])
def test_each_layer_gets_its_own_errors_with_the_program_and_its_words(monkeypatch, words, missing, late, failed):
    """Нет программы у слоя маршрутизации — «функции нет» (`RoutingUnavailable`),
    а не отказ операции; срок и код — отказ операции. В словах — программа и stderr."""
    zone = ZoneRuns(monkeypatch)
    for answer, want in ((FileNotFoundError(2, "nft"), missing), (subprocess.TimeoutExpired(["nft"], 5), late),
                         ((1, b"", b"boom\n"), failed)):
        zone.on(("nft",), answer)
        with pytest.raises(want) as ei:
            zonexec.run(["nft", "-f", "-"], stdin=b"x", timeout=5, check=True, errors=words)
        assert "nft" in str(ei.value)
        if want is late and isinstance(answer, subprocess.TimeoutExpired):
            assert not isinstance(ei.value, base.RoutingUnavailable), "срок — не «функции нет»"
    assert str(ei.value).endswith("boom"), str(ei.value)


# ── прежние команды гостя: программа, аргументы, срок, stdin ────────────────
def _conf(tmp_path):
    (tmp_path / "awg0.conf").write_text(f"[Interface]\nPrivateKey = {KEY}\nAddress = 10.8.1.1/24\n", encoding="utf-8")
    return str(tmp_path / "awg0.conf")


CALLS = [
    ("show_dump", lambda t: awg.show_dump("awg1"), [(("awg", "show", "awg1", "dump"), None, 15)]),
    ("awg_responding", lambda t: awg.awg_responding(), [(("awg", "show", "awg0"), None, 15)]),
    ("pubkey_of", lambda t: awg.pubkey_of(KEY), [(("awg", "pubkey"), (KEY + "\n").encode(), 15)]),
    ("ensure_second_address", lambda t: awg.ensure_second_address("169.254.88.1/26"),
     [(("ip", "addr", "replace", "169.254.88.1/26", "dev", "awg0"), None, 10)]),
    ("drop_second_address", lambda t: awg.drop_second_address("169.254.88.1/26"),
     [(("ip", "addr", "del", "169.254.88.1/26", "dev", "awg0"), None, 10)]),
    ("restart_server", lambda t: awg.restart_server(),
     [(("ip", "link", "set", "awg0", "down"), None, 30), (("awg", "setconf", "awg0", "{dir}/awg0.setconf"), None, 60),
      (("ip", "link", "set", "awg0", "up"), None, 30)]),
    ("blocked_ips", lambda t: awg.blocked_ips(),
     [(("iptables", "-w", "5", "-S", "FORWARD"), None, 15),
      (("nft", "-j", "list", "set", "inet", "awg_bot_drop", "blocked4"), None, 15)]),
    ("peers", lambda t: inzone.InZone().peers("awglink"), [(("awg", "show", "awglink", "dump"), None, 5)]),
    ("live_addrs", lambda t: inzone.InZone().live_addrs("awglink"),
     [(("ip", "-4", "-o", "addr", "show", "dev", "awglink"), None, 5)]),
    ("peer_allowed_live", lambda t: inzone.InZone().peer_allowed_live("awgpair", KEY, ["10.99.98.1/32", "0.0.0.0/0"]),
     [(("awg", "set", "awgpair", "peer", KEY, "allowed-ips", "10.99.98.1/32,0.0.0.0/0"), None, 20)]),
    ("lanmap_present", lambda t: inzone.InZone().lanmap_present(), [(("nft", "list", "tables"), None, 15)]),
    ("seen", lambda t: inzone.InZone().seen(), [(("nft", "-j", "list", "table", "inet", "awg_bot_route"), None, 5)]),
    ("ZoneHost.run", lambda t: inzone.ZoneHost().run(["ip", "-j", "rule", "show"], timeout=7.9),
     [(("ip", "-j", "rule", "show"), None, 7)]),
    ("ping", lambda t: inzone.InZone().ping("10.99.99.2", 3, 2),
     [(("ping", "-c", "3", "-i", "0.3", "-W", "2", "10.99.99.2"), None, 10)]),
]


@pytest.mark.parametrize("name, call, want", CALLS, ids=[c[0] for c in CALLS])
def test_every_previous_command_keeps_its_program_arguments_and_ceiling(monkeypatch, tmp_path, name, call, want):
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONF_PATH", _conf(tmp_path))
    monkeypatch.setattr(blocks_zone, "_moved", False)
    zone = ZoneRuns(monkeypatch)
    try:
        call(tmp_path)
    except (awg.AwgError, base.RoutingError):
        pass                                          # исход разбора пустого вывода здесь не предмет
    want = [(tuple(a.replace("{dir}", str(tmp_path)) for a in argv), stdin, t) for argv, stdin, t in want]
    assert zone.runs == want, zone.runs


def test_facts_run_the_same_probes_and_read_the_unit_file(monkeypatch, tmp_path):
    zone = ZoneRuns(monkeypatch).on(("dnsmasq", "--version"), (0, b"Dnsmasq version 2.90\nCompile time options: nftset\n", b""))
    monkeypatch.setattr(inzone, "UNIT_DIRS", (str(tmp_path / "etc"), str(tmp_path / "lib")))
    monkeypatch.setattr(config, "ROUTING_DNSMASQ_SERVICE", "awg-bot-guest-dns")
    got = inzone.InZone().facts("awglink", ["10.8.1.0/24"])
    assert zone.runs == [(("ip", "-V"), None, 5), (("dnsmasq", "--version"), None, 5),
                         (("ip", "link", "show", "awglink"), None, 5), (("ip", "-j", "route", "show", "10.8.1.0/24"), None, 5)]
    assert got.resolver_unit is False, "файла юнита нет — юнита нет"
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "awg-bot-guest-dns.service").write_text("[Unit]\n", encoding="utf-8")
    assert inzone.InZone().facts(None, []).resolver_unit is True
    assert not [a for a in zone.argv() if a[0] == "systemctl"]


def test_applying_the_conf_is_a_code_strip_then_syncconf_from_one_budget(monkeypatch, tmp_path):
    """Срез расширений awg-quick — кодом (гость не root, `awg-quick strip` требует root): из
    программ остаётся одна syncconf со сроком из прежнего запаса 15 с, во временном файле — срез."""
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONF_PATH", _conf(tmp_path))
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    fed = []
    zone = ZoneRuns(monkeypatch).on(("awg", "syncconf"), lambda a, i: fed.append(open(a[3]).read()) or (0, b"", b""))
    awg.apply_config()
    [(sync, _s, t)] = zone.runs
    assert sync[:3] == ("awg", "syncconf", "awg0") and 1 <= t <= 15
    assert fed == [f"[Interface]\nPrivateKey = {KEY}\n\n"], fed
    assert sorted(p.name for p in tmp_path.iterdir()) == ["awg0.conf"], "временный файл остался"


def test_an_unreadable_conf_is_refused_without_syncconf(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONF_PATH", str(tmp_path / "awg0.conf"))
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    zone = ZoneRuns(monkeypatch)
    with pytest.raises(awg.AwgError):
        awg.apply_config()
    assert zone.argv() == []
    assert list(tmp_path.iterdir()) == [], "временный файл остался"
