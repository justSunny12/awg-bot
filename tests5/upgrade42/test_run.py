"""Сборка рядом: файлы по своим местам с владельцами, отчёт без секретов, повтор даёт то же, оборванное не сходит за готовое.

Цена ошибки: выход прошлой попытки, поставленный на место вместо нового; токен в отчёте, который человек пришлёт в чат.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from awgbot.upgrade42 import __main__ as entry
from awgbot.upgrade42 import report
from awgbot.upgrade42.errors import MoveError, SourceError
from awgbot.upgrade42.move import run as build
from awgbot.upgrade42.move.db import NewBase
from awgbot.upgrade42.site import DB, conf, role, site
from awgbot.upgrade42.source.files import Tree
from tests5.upgrade42.conftest import SETS
from tests5.upgrade42.host import AWG, TOKEN, Host

QUIET = [n for n in SETS if not n.startswith("pair_")]
NOW = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)


def move(h: Host, out: Path):
    tree = Tree(h.root)
    found = conf(tree)
    return build.run(site(h.root, tree, found, role(found)), out, NOW)


def state(out: Path) -> dict[str, object]:
    """Выход целиком; база — дампом: страницы SQLite от запуска к запуску свои. Линию без ключа схема берёт случайной."""
    found: dict[str, object] = {str(p.relative_to(out)): (p.stat().st_mode & 0o777, p.read_bytes())
                                for p in out.rglob("*") if p.is_file() and p.name != "bot.db"}
    con = sqlite3.connect(out / build.ROOT / DB[1:])
    found["db"] = [x for x in con.iterdump() if "'db_line'" not in x]
    con.close()
    return found


@pytest.mark.parametrize("name", QUIET)
def test_every_file_is_listed_with_its_owner_and_nothing_else_lies_there(at_host, tmp_path, name):
    h, out = at_host(name), tmp_path / "stage"
    move(h, out)
    rows = [x.split(" ", 2) for x in (out / "owners").read_text().splitlines()]
    root = out / build.ROOT
    assert sorted(p for _o, _m, p in rows) == sorted(f"/{p.relative_to(root)}" for p in root.rglob("*") if p.is_file())
    for owner, mode, path in rows:
        assert (root / path[1:]).stat().st_mode & 0o777 == int(mode, 8)
        assert owner == ("root" if path.startswith(("/etc/awg-bot/core/", "/etc/awg-gw/")) else "agent")
    assert (out / build.DONE).is_file() and out.stat().st_mode & 0o777 == 0o700
    assert ("/etc/awg-bot/core/bot.env" in {p for *_x, p in rows}) == (h.role == "server")


@pytest.mark.parametrize("name", QUIET)
def test_no_secret_is_said(at_host, tmp_path, name, capsys):
    h, out = at_host(name), tmp_path / "stage"
    h.put("/etc/awg-bot/env", (h.root / "etc/awg-bot/env").read_text() + "ODD_NAME=DUMMYvalue\nDUMMY line\n")
    assert entry.main(["--root", str(h.root), "move", "--out", str(out)]) == 0
    said = capsys.readouterr()
    told = (out / "report.txt").read_text() + (out / "counts").read_text()
    assert "ODD_NAME" in told and "DUMMY" not in told + said.out + said.err and TOKEN[:9] not in told


@pytest.mark.parametrize("name", ["users", "gateways", "gateway_host"])
def test_a_second_run_clears_the_first_and_gives_the_same(at_host, tmp_path, name):
    h, out = at_host(name), tmp_path / "stage"
    move(h, out)
    was = state(out)
    (out / build.ROOT / "left-over").write_text("x")
    move(h, out)
    assert state(out) == was


@pytest.mark.parametrize("at", [1, 5, 20])
def test_a_broken_run_is_not_done_and_the_next_one_starts_over(at_host, tmp_path, monkeypatch, at):
    h, out = at_host("users"), tmp_path / "stage"
    move(h, out)
    was, real, left = state(out), NewBase.put, [at]

    def broken(self, rows):
        left[0] -= 1
        if not left[0]:
            raise MoveError(rows.table, "refused", "SQLITE_FULL")
        return real(self, rows)
    monkeypatch.setattr(NewBase, "put", broken)
    with pytest.raises(MoveError):
        move(h, out)
    assert not (out / build.DONE).exists() and not (out / build.ROOT / DB[1:]).exists()
    monkeypatch.undo()
    move(h, out)
    assert state(out) == was


def test_a_directory_of_somebody_else_is_not_cleared(at_host, tmp_path):
    h, out = at_host("clean"), tmp_path / "stage"
    out.mkdir()
    (out / "mine").write_text("x")
    with pytest.raises(MoveError, match="exists"):
        move(h, out)
    (tmp_path / "link").symlink_to(out)
    with pytest.raises(MoveError, match="exists"):
        move(h, tmp_path / "link")
    assert (out / "mine").read_text() == "x"
    move(h, tmp_path / "ours")
    (tmp_path / "to-ours").symlink_to(tmp_path / "ours")
    with pytest.raises(MoveError, match="exists"):
        move(h, tmp_path / "to-ours")
    assert (tmp_path / "ours" / build.DONE).exists(), "по ссылке не убираем и свой"


def test_the_report_counts_what_was_laid(at_host, tmp_path, ask):
    h, out = at_host("gateways"), tmp_path / "stage"
    got = move(h, out)
    new = out / build.ROOT / DB[1:]
    for table in ("clients", "devices", "identities", "gateways", "traffic_samples", "st_slots"):
        assert got.laid[table] == ask(new, f"SELECT COUNT(*) FROM {table}")[0][0], table
    assert got.service == ask(h.db, "SELECT COUNT(*) FROM clients WHERE is_service = 1")[0][0] == 1
    assert f"{dict(report._MAIN)['clients']}: {got.laid['clients'] - 1}\n" in got.text(), "служебного профиля человек не видит"
    assert got.slots == tuple(ask(h.db, "SELECT id, label FROM gateways ORDER BY id"))
    kept = ask(h.db, "SELECT COUNT(*) FROM server_state WHERE value <> ''")[0][0]
    assert sum(sum(c.values()) for c in got.keys.by.values()) == kept, "у каждого ключа одна судьба"


def test_what_was_agreed_to_is_counted_apart(at_host, tmp_path):
    h, out = at_host("gateways"), tmp_path / "stage"
    h.setting("ssh_allow: []", 'ssh_allow: ["2001:db8::1"]')
    h.put("/etc/awg-bot/conf/mine.yaml", "colour: blue\n")
    move(h, out)
    assert "вход открыт любому адресу IPv4" in (out / "report.txt").read_text()
    was = (out / "counts").read_text()
    assert dict(x.split("=") for x in was.splitlines()) == {
        "same_code": "0", "settings_changed": "1", "settings_unknown": "1", "ssh_closed": "1", "hand_lines": "0", "slot_1": "1", "slot_2": "1"}
    h.key("online_count", "77")
    h.sql("DELETE FROM traffic_samples")
    move(h, out)
    assert (out / "counts").read_text() == was, "работа бота между сборками согласия не отменяет"


def test_lines_added_by_hand_and_peers_out_of_the_base_are_told(at_host, tmp_path):
    """Строки человека 5.0.0 снимет: сказать надо до согласия, именами — в самих строках бывают команды и ключи."""
    h, out = at_host("users"), tmp_path / "stage"
    assert "уйдут строки" not in move(h, out).text() and "нет в базе" not in move(h, out).text()
    at = next((h.root / AWG.lstrip("/")).glob("*.conf"))
    at.write_text(at.read_text().replace("[Interface]\n", "[Interface]\nPostUp = echo DUMMYSECRET\ntable = off\n", 1)
                  + "\n[Peer]\nPublicKey = DUMMYHAND=\nAllowedIPs = 10.8.1.250/32\nPersistentKeepalive = 25\n"
                  + "\n[Peer]\nPublicKey = DUMMYPROBE=\nAllowedIPs = 169.254.88.7/32\nEndpoint = 192.0.2.1:1\n")
    text = move(h, out).text()
    assert f"из {AWG}/{at.name} уйдут строки: PostUp, Table, PersistentKeepalive " in text and "DUMMY" not in text
    assert "нет в базе: 1 — встанут в «Устройства без пользователя»" in text, "пир зонда уходит вместе с кворумом"
    assert "hand_lines=3\n" in (out / "counts").read_text()


def test_a_service_that_was_here_before_goes_by_agreement(at_host, tmp_path):
    h, out = at_host("gateway_host"), tmp_path / "stage"
    said = report.DNS_OFF
    assert said not in move(h, out).text() and "DNS_OFF=1\n" in (out / "host").read_text()
    h.drop("/etc/awg-gw/dnsmasq.installed")
    assert said in move(h, out).text() and "DNS_OFF=1\n" in (out / "host").read_text()
    assert "dns_off=1\n" in (out / "counts").read_text()
    h.put("/etc/dnsmasq.d/bridge", "interface=br0\n")
    assert said not in move(h, out).text() and "DNS_OFF" not in (out / "host").read_text(), "чужую службу не трогаем"


def test_a_refusal_of_the_move_names_the_place_only(at_host, tmp_path, capsys):
    h, out = at_host("users"), tmp_path / "stage"
    h.key("updates_muted", "DUMMY")
    assert entry.main(["--root", str(h.root), "move", "--out", str(out)]) == entry.REFUSED
    said = capsys.readouterr()
    assert re.match(r"REFUSE=move\nWHAT=server_state\.updates_muted: value\n", said.out) and "DUMMY" not in said.out + said.err


@pytest.mark.parametrize("fails, code, starts", [(SourceError("bot.db", "changed"), entry.REFUSED, "REFUSE=read"),
                                                 (KeyError("DUMMY"), 1, "")])
def test_an_error_of_the_program_is_told_without_its_text(at_host, tmp_path, monkeypatch, capsys, fails, code, starts):
    def broken(*_args: object) -> None:
        raise fails
    monkeypatch.setattr(entry, "run", broken)
    h = at_host("clean")
    assert entry.main(["--root", str(h.root), "move", "--out", str(tmp_path / "stage")]) == code
    said = capsys.readouterr()
    assert said.out.startswith(starts) and "DUMMY" not in said.out + said.err
    assert code != 1 or "KeyError: test_run.py:" in said.err
