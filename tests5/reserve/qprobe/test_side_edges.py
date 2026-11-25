"""Сторона зондов на стыках: замок записи и два пишущих, эпизоды строк журнала, границы параметра и порта."""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from awgbot.agent.peers import model as peers_model
from awgbot.agent.reserve.quorum.api import QuoRefused
from awgbot.agent.reserve.quorum.model import PEERS_SYNC_S
from awgbot.agent.reserve.quorum.probe_side import probe_text
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import AwgOpt
from awgbot.core.zone import model as zone_model
from tests5.reserve.qprobe._make import (IFACE, PEER_IP, ROW_HOST, Rig, codes, host_refused, key, lines, make,
                                         peer_st, quo, watched)

_pm: Any = peers_model
_zm: Any = zone_model
_qw: Any = words


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


def _write_locked(tmp_path: Path) -> bool:
    """Держит ли кто-то замок записи базы стенда: второе соединение просит его без ожидания."""
    con = sqlite3.connect(tmp_path / "qprobe.db", timeout=0, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        return True
    else:
        con.execute("ROLLBACK")
        return False
    finally:
        con.close()


def _after_first_read(rig: Rig, action: Callable[[], object]) -> None:
    """Второй пишущий вклинивается между чтением записи без замка и транзакцией: `action` идёт сразу за первым
    чтением состояния."""
    state: Any = rig.state
    get = state.get
    fired: list[int] = []

    def _get(k: str) -> str | None:
        value: str | None = get(k)
        if not fired:
            fired.append(1)
            action()
        return value
    state.get = _get


def _with_mine(tmp_path: Path) -> Rig:
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.qprobe_in(rig.word())
    return rig


# ── замок записи и два пишущих ───────────────────────────────────────────────
def test_every_write_holds_the_write_lock_before_it_writes(tmp_path: Path) -> None:
    """Цена ошибки: между чтением и записью вклинивается второй пишущий — один из двух теряет своё."""
    rig = make(tmp_path)
    state: Any = rig.state
    put, delete = state.put, state.delete
    held: list[bool] = []

    def _put(k: str, value: str, **kw: Any) -> bool:
        held.append(_write_locked(tmp_path))
        return bool(put(k, value, **kw))

    def _delete(k: str) -> None:
        held.append(_write_locked(tmp_path))
        delete(k)
    state.put, state.delete = _put, _delete
    rig.side.tick()
    rig.side.qprobe_in(rig.word())
    rig.unpair()
    rig.side.tick()
    assert held == [True, True, True]


def test_nothing_to_write_takes_no_write_lock(tmp_path: Path) -> None:
    """Такт частый: замок записи на каждом такте задерживал бы остальных пишущих."""
    rig = _with_mine(tmp_path)
    state: Any = rig.state
    get = state.get
    held: list[bool] = []

    def _get(k: str) -> str | None:
        held.append(_write_locked(tmp_path))
        value: str | None = get(k)
        return value
    state.get = _get
    rig.side.tick()
    assert rig.side.qprobe_in(rig.word()) is True
    assert held and not any(held)


def test_neighbours_are_called_outside_the_write_lock_and_peers_stand_before_the_word(tmp_path: Path) -> None:
    """Цена ошибки: служба хоста под замком записи держит всех пишущих на свой срок; слово раньше пиров — зонд
    второй стороны стучится в интерфейс, который его ещё не знает."""
    rig = make(tmp_path)
    world: Any = rig
    p, h = rig._p, rig._h
    held: list[tuple[str, bool]] = []
    stood: list[list[str]] = []

    def _p(op: str, **args: Any) -> None:
        held.append((op, _write_locked(tmp_path)))
        p(op, **args)

    def _h(op: str, **args: Any) -> None:
        held.append((op, _write_locked(tmp_path)))
        h(op, **args)

    def say(word: Any) -> bool:
        held.append(("say", _write_locked(tmp_path)))
        stood.append(rig.pops("probe_put"))
        return True
    world._p, world._h = _p, _h
    rig.session.reset("say").answer_with("say", say)
    rig.side.tick()
    rig.side.qprobe_in(rig.word())
    rig.away(True)
    rig.side.apply()
    rig.unpair()
    rig.side.tick()
    assert {"show", "addr_put", "probe_put", "params", "say", "quo_state", "quo_up", "drop", "addr_drop",
            "quo_wipe"} <= {op for op, _ in held}
    assert not [op for op, locked in held if locked]
    assert stood == [["probe_put"] * 3]


def test_tick_keeps_the_own_probe_taken_between_its_read_and_its_write(tmp_path: Path) -> None:
    """Цена ошибки: такт пишет узлы по прочитанному до слова — принятые параметры своего зонда пропадают."""
    rig = make(tmp_path)
    word = rig.word()
    _after_first_read(rig, lambda: rig.side.qprobe_in(word))
    rig.side.tick()
    rec = rig.rec()
    assert rec.mine is not None and rec.mine.probe == word.probe and len(rec.nodes) == 3


def test_word_keeps_the_nodes_made_between_its_read_and_its_write(tmp_path: Path) -> None:
    """Цена ошибки: слово пишет запись без узлов поверх заведённых — ключи всех зондов заводятся заново."""
    rig = make(tmp_path)
    word = rig.word()
    _after_first_read(rig, rig.side.tick)
    assert rig.side.qprobe_in(word) is True
    nodes = rig.rec().nodes
    assert rig.rec().mine is not None and len(nodes) == 3
    rig.side.tick()
    assert rig.rec().nodes == nodes


def test_second_writer_of_the_same_nodes_writes_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    _after_first_read(rig, rig.side.tick)
    rig.side.tick()
    assert rig.state.writes == 1 and codes(caplog).count("probes_nodes") == 1
    assert rig.pops("show") == ["show"] and len(rig.words()) == 1


def test_second_writer_of_the_same_word_writes_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    word = rig.word()
    _after_first_read(rig, lambda: rig.side.qprobe_in(word))
    assert rig.side.qprobe_in(word) is True
    assert rig.state.writes == 1 and codes(caplog).count("qprobe_in") == 1


# ── узлы записи ──────────────────────────────────────────────────────────────
def test_members_without_a_place_in_the_plan_make_no_record(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.members("b7")
    rig.side.tick()
    assert rig.raw() is None and rig.state.writes == 0


def test_record_of_the_other_line_is_told_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    rig.plant(replace(rig.rec(), l="b"))
    rig.restart()
    rig.side.tick()
    rig.side.tick()
    assert codes(caplog).count("probes_bad") == 1


def test_node_with_an_address_off_the_plan_gets_the_planned_one_and_keeps_its_keys(tmp_path: Path) -> None:
    """Цена ошибки: пир-зонд узла стоит с адресом, с которого узел не стучится, — его голос «не вижу»."""
    rig = make(tmp_path)
    rig.side.tick()
    rec = rig.rec()
    off: Any = "169.254.88.40"
    rig.plant(replace(rec, nodes=(replace(rec.nodes[0], addr=off), *rec.nodes[1:])))
    rig.side.tick()
    assert rig.rec() == rec


def test_changed_members_are_told_with_the_counts(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.members("a", "b", "a1", "a2")
    rig.side.tick()
    rig.members("a", "b", "a2", "a3")
    rig.side.tick()
    assert [line[1:] for line in lines(caplog, "probes_nodes")] == [(4, 0), (1, 1)]


def test_repeated_member_gets_one_node(tmp_path: Path) -> None:
    """Цена ошибки: запись с двумя зондами одного узла не разбирается — ключи всех узлов меняются каждым тактом."""
    rig = make(tmp_path)
    rig.members("a", "b", "a1", "a1")
    rig.side.tick()
    writes = rig.state.writes
    rig.side.tick()
    assert [n.node for n in rig.rec().nodes] == ["a", "b", "a1"] and rig.state.writes == writes


# ── слово и строки журнала ───────────────────────────────────────────────────
def test_failed_say_is_told_once_per_episode_and_never_with_its_text(tmp_path: Path,
                                                                     caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    secret = str(rig.node("b").priv)
    rig.breaks("session.say", RuntimeError(secret))
    rig.members(g=2)
    rig.side.tick()
    rig.side.tick()
    assert codes(caplog).count("qprobe_say") == 1
    rig.mends("session.say")
    rig.side.tick()
    rig.breaks("session.say", RuntimeError(secret))
    rig.members(g=3)
    rig.side.tick()
    assert codes(caplog).count("qprobe_say") == 2 and secret not in caplog.text


def test_text_of_a_neighbour_failure_stays_out_of_the_journal(tmp_path: Path,
                                                              caplog: pytest.LogCaptureFixture) -> None:
    """Текст чужого исключения может нести что угодно, в том числе ключ: в журнал идёт только имя его типа."""
    rig = _with_mine(tmp_path)
    secret = str(rig.node("a1").psk)
    rig.breaks("peers.show", RuntimeError(secret))
    rig.breaks("peers.params", RuntimeError(secret))
    rig.up_fail["awgqbh"] = RuntimeError(secret)
    rig.shift(PEERS_SYNC_S)
    rig.side.tick()
    rig.side.apply()
    assert {"probe_peers_read", "probe_params", "probe_up_unknown"} <= set(codes(caplog))
    assert secret not in caplog.text


def test_refusals_of_the_host_are_told_by_their_codes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path, paired=False)
    rig.ns = True
    rig.breaks("host.quo_wipe", QuoRefused("netns", "DUMMY detail"))
    rig.side.tick()
    rig.breaks("host.quo_state", host_refused("timeout"))
    rig.shift(PEERS_SYNC_S)
    rig.side.tick()
    assert lines(caplog, "probe_wipe") == [("probe_wipe", "netns")]
    assert lines(caplog, "probe_state") == [("probe_state", "unavailable:timeout")]
    assert "DUMMY detail" not in caplog.text


def test_unknown_params_are_told_once_per_episode(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.breaks("peers.params")
    for _ in range(3):
        rig.side.tick()
    assert codes(caplog).count("probe_params") == 1
    rig.mends("peers.params")
    rig.side.tick()
    rig.breaks("peers.params")
    rig.side.tick()
    assert codes(caplog).count("probe_params") == 2
    rig.unpaired()
    rig.side.tick()
    assert codes(caplog).count("probe_params") == 3


def _params_srcs(caplog: pytest.LogCaptureFixture) -> list[Any]:
    """Источники строк `probe_params` по порядку."""
    return [args[1] for args in lines(caplog, "probe_params")]


def test_params_line_episode_is_kept_per_source(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: ответ одного источника закрывает эпизод другого — при постоянном сбое строка идёт каждым
    кругом."""
    rig = _with_mine(tmp_path)
    rig.away(True)
    rig.breaks("addrs.peer_ip")
    for _ in range(5):
        rig.side.tick()
        rig.side.apply()
    assert _params_srcs(caplog) == ["peer_ip"]
    rig.mends("addrs.peer_ip")
    rig.side.apply()
    rig.breaks("addrs.peer_ip")
    rig.side.apply()
    assert _params_srcs(caplog) == ["peer_ip", "peer_ip"]


def test_each_failed_source_gets_its_own_params_line(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = _with_mine(tmp_path)
    rig.away(True)
    rig.breaks("addrs.peer_ip")
    rig.side.apply()
    rig.breaks("peers.params")
    for _ in range(2):
        rig.side.tick()
        rig.side.apply()
        assert rig.side.qprobe_in(rig.word()) is True
    assert _params_srcs(caplog) == ["peer_ip", "params"]


def test_told_once_lines_start_anew_after_unpaired(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.members("a", "b", "b7")
    rig.breaks("session.say")
    rig.breaks("peers.params")
    for _ in range(2):
        rig.side.tick()
        rig.side.tick()
        rig.unpaired()
    assert [codes(caplog).count(c) for c in ("probe_params", "probes_node")] == [2, 2]
    rig.mends("peers.params")
    for _ in range(2):
        rig.side.tick()
        rig.side.tick()
        rig.unpaired()
    assert codes(caplog).count("qprobe_say") == 2


def test_without_main_interface_there_is_no_word_and_no_params_line(tmp_path: Path,
                                                                    caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.no_main = True
    rig.side.tick()
    assert rig.words() == [] and rig.side.probe_for("a1", "h") is None
    assert rig.pops("params") == [] and "probe_params" not in codes(caplog)


def test_main_interface_is_picked_by_its_role(tmp_path: Path) -> None:
    """Цена ошибки: зонды встают пирами интерфейса окна переезда и пропадают вместе с ним."""
    rig = make(tmp_path)

    def ifaces() -> list[Any]:
        rig._p("ifaces")
        return [_pm.Iface(name="awg9", role="moving", subnet="10.8.9.0/24", port=None, declared=None),
                _pm.Iface(name=IFACE, role="main", subnet="10.8.1.0/24", port=443, declared=None)]
    rig.peers.reset("ifaces").answer_with("ifaces", ifaces)
    rig.side.tick()
    used = {a["iface"] for op in ("addrs", "show", "addr_put", "probe_put", "params") for a in rig.pargs(op)}
    assert used == {IFACE} and len(rig.words()) == 1


def test_probe_text_is_the_config_line_by_line() -> None:
    p = _qw.ProbeParams(addr="169.254.88.5", priv=key(0xE1), opts=(AwgOpt("Jc", "4"), AwgOpt("H1", "77")),
                        peer_pub=key(0xE2), psk=key(0xE3), allowed="169.254.88.1", endpoint="192.0.2.10:443")
    assert probe_text(p).split("\n") == [
        "[Interface]", "Address = 169.254.88.5/32", f"PrivateKey = {key(0xE1)}", "Jc = 4", "H1 = 77", "",
        "[Peer]", f"PublicKey = {key(0xE2)}", f"PresharedKey = {key(0xE3)}", "AllowedIPs = 169.254.88.1/32",
        "Endpoint = 192.0.2.10:443", ""]


# ── слово второго сервера ────────────────────────────────────────────────────
@pytest.mark.parametrize("over, what", [({"addr": "169.254.88.68/32"}, "addr"),
                                        ({"allowed": "169.254.88.65/32"}, "allowed"),
                                        ({"endpoint": ":51820"}, "endpoint")])
def test_params_that_would_spoil_the_record_are_refused_by_form(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                                                over: dict[str, Any], what: str) -> None:
    """Цена ошибки: запись с адресом не по форме не разберётся — ключи всех узлов заведутся заново."""
    rig = make(tmp_path)
    rig.side.tick()
    before = rig.raw()
    assert rig.side.qprobe_in(rig.word(**over)) is True
    assert rig.raw() == before
    assert [line[-1] for line in lines(caplog, "qprobe_form")] == [what]
    assert "qprobe_host" not in codes(caplog)


def test_address_that_is_not_known_is_not_a_source(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Её `st` нет, адрес её записи не определился: остаётся строка пары — и только её адрес годится."""
    rig = make(tmp_path)
    rig.st(None)
    rig.peer_ip(None)
    assert rig.side.qprobe_in(rig.word(endpoint=f"{PEER_IP}:51820")) is True
    assert rig.raw() is None and codes(caplog).count("qprobe_host") == 1
    assert rig.side.qprobe_in(rig.word(endpoint=f"{ROW_HOST}:51820")) is True
    assert rig.rec().mine is not None


# ── свои интерфейсы ──────────────────────────────────────────────────────────
def test_own_probe_recorded_for_my_own_line_is_not_wanted(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path)
    rec = rig.rec()
    assert rec.mine is not None
    rig.plant(replace(rec, mine=replace(rec.mine, l="a")))
    assert dict(rig.side.wanted()) == {}


@pytest.mark.parametrize("port, want", [(0, None), (1, 1), (65535, 65535), (65536, None)])
def test_port_outside_the_range_is_unknown(tmp_path: Path, port: int, want: int | None) -> None:
    rig = _with_mine(tmp_path)
    rig.st(peer_st(quorum=quo("b", port)))
    assert rig.side.wanted()["awgqbh"].port == want


def test_away_without_the_peer_address_wants_no_clone(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path)
    rig.away(True)
    rig.peer_ip(None)
    assert sorted(rig.side.wanted()) == ["awgqbh"]


def test_extra_interfaces_go_down_in_alphabet_order(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()

    def state() -> Any:
        rig._h("quo_state")
        return _zm.QuoState(ns=True, ifaces=tuple(_zm.QuoIface(name=n, conf=True, up=True, handshake_age=None)
                                                  for n in ("awgqbr", "awgqah")))
    rig.host.reset("quo_state").answer_with("quo_state", state)
    rig.side.apply()
    assert [a["name"] for a in rig.hargs("quo_down")] == ["awgqah", "awgqbr"]
