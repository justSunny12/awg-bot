"""Пара со вторым сервером прежнего выпуска — без новой формы канала (`id1`): что этот
сервер ему не шлёт, что от него не принимает и что с ним продолжает работать.

Живые сокеты канала пары (слушатель пригласившего на петле) поверх временной БД
и настоящих сервисов резерва; источники слов (такт пакета, такт кворума, журнал) —
настоящие функции.

Цена ошибки: реплика и журнал новой схемы базы, ушедшие прежнему выпуску, —
переезд пользователей в данные, которые он не прочтёт; пакет, собираемый на каждую
правку ради запрета отправки, — копия базы раз в десять секунд впустую; его пакет,
отвергнутый `pkg_bad`, — пересборка у него раз в пять минут и файлы базы на его
диске без конца; пакет, принятый без записи, но сочтённый «на месте», — открытие
зоны по пустоте; заглушённое слово возврата — эпизод, начатый до обновления, не
кончается никогда.
"""
from __future__ import annotations

import asyncio
import os
import types

import pytest

from awgbot.common import pairid1
from awgbot.domain.services.reserve import compat, floor
from awgbot.domain.services.reserve import package
from awgbot.runtime import pairlink, rsvactions
from awgbot.runtime.pairlink import common as plc
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration.test_gwlink_channel import _free_port, _Gw, _until

pytestmark = pytest.mark.integration
rsv = rc.rsv

PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)    # сервер 4.2.0
NEW = list(compat.caps())


class _Reached(Exception):
    """Такт дошёл до шага, который у стороны без id1 не должен начинаться."""


def _peer(services, caps: list[str]) -> None:
    services.rsv_put("rsv_peer_state", {"session": True, "name": "Beta", "version": "4.2.0", "caps": list(caps)})


@pytest.fixture()
def paired(services, rsv):
    rc.pair_row(services)
    _peer(services, PRIOR)
    return services


# ── источники ────────────────────────────────────────────────────────────────

def test_the_journal_is_off_with_a_side_that_has_jrn1_but_no_id1(paired, monkeypatch):
    monkeypatch.setattr(compat, "caps", lambda: list(compat.CAPS) + list(compat.JOURNAL_CAPS))
    assert "jrn1" in PRIOR and pairid1.CAP not in PRIOR, "условие теста: прежний выпуск объявляет журнал"
    assert paired.reserve_jrn_on() is False
    assert paired._pkg_journal() is False, "пакет ушёл бы снимком журнала"
    assert "jrn" not in paired.reserve_st_body()
    _peer(paired, list(compat.CAPS) + list(compat.JOURNAL_CAPS))
    paired.__dict__.pop("_jrn_caps_cache", None)
    assert paired.reserve_jrn_on() is True, "условие теста: с id1 у обеих журнал включается"


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self) -> float:
        return self.t


def test_a_hundred_ticks_build_no_package_and_no_quorum_words_for_a_side_without_id1(paired, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(package, "time", types.SimpleNamespace(monotonic=clock.monotonic))
    builds: list[bool] = []
    monkeypatch.setattr(paired, "reserve_pkg_build", lambda force=False: builds.append(force))
    refresh: list[int] = []

    def _refresh():
        refresh.append(1)
        raise _Reached()
    monkeypatch.setattr(paired, "reserve_quorum_refresh", _refresh)
    paired.reserve_keys_init()
    for _ in range(100):
        paired.reserve_pkg_mark()
        clock.t += 11
        assert paired.reserve_pkg_tick() is None
        assert paired.quorum_tick() == []
    assert builds == [] and refresh == [], "пакет или состав кворума собирались для стороны без id1"
    _peer(paired, NEW)
    clock.t += 11
    paired.reserve_pkg_tick()
    with pytest.raises(_Reached):
        paired.quorum_tick()
    assert builds and refresh, "условие теста: со стороной с id1 оба такта доходят до сборки"


def test_a_side_that_has_not_named_its_caps_is_not_below_the_floor(paired):
    _peer(paired, [])
    assert paired.reserve_peer_below_floor() is False
    _peer(paired, PRIOR)
    assert paired.reserve_peer_below_floor() is True


def test_the_planned_pause_does_not_go_to_a_side_without_id1(paired, monkeypatch):
    from awgbot.common.quorum import members as qm
    monkeypatch.setattr(paired, "reserve_quorum_mine", lambda: qm.Members.make("a", 1, ["a", "b"]))
    monkeypatch.setattr(paired, "reserve_quorum_active", lambda: True)
    monkeypatch.setattr(paired, "reserve_online", lambda: True)
    assert not [a for a in paired.reserve_quorum_pause_actions(60) if a[0] == "send"]
    _peer(paired, NEW)
    assert [a for a in paired.reserve_quorum_pause_actions(60) if a[0] == "send"], "условие теста: с id1 — уходит"


# ── пакет стороны без id1 ────────────────────────────────────────────────────

def test_the_package_of_a_side_without_id1_is_named_in_st_but_not_on_disk(paired, monkeypatch):
    assert paired.reserve_pkg_in_bare(5, "DUMMY-fp") == ("pkg_ok", "")
    assert not os.path.exists(package.guest_pkg_path()), "пакет стороны без id1 лёг на диск"
    assert paired.reserve_st_body()["pkg"] == {"gen": 5, "fp": "DUMMY-fp"}
    assert paired.reserve_pkg_in_present() is False
    launched: list = []
    monkeypatch.setattr(paired, "_rsvopen_launch", lambda *a, **k: launched.append(a))
    monkeypatch.setattr(paired, "reserve_directions", lambda: {"in": (True, ""), "out": (True, "")})
    assert paired.reserve_open_block() == floor.NO_DATA
    assert paired.reserve_open_block(need_box=False) == floor.NO_DATA
    assert paired.reserve_go_req_in(5, "button"), "переезд кнопкой к себе по пакету без записи запущен"
    paired.rsv_update("rsv_view", code={"open": True})
    for kind, case in (("dead", "H1"), ("code", "H4")):
        eventkit.take(paired)
        acts = paired.reserve_open_by_points({"code": "DUMMY"}, kind, case)
        said = [e.name for e in eventkit.take(paired)]
        assert said == [ev.name(ev.evt_reserveSwitch_hosting_failed, "blocked")] and \
            not [a for a in acts if a[0] == "notify"], (said, acts)
    assert launched == [] and paired.reserve_in() == "idle", "открытие по пакету без записи запущено"


def test_a_bare_package_is_refused_while_her_guest_is_here(paired):
    paired.rsv_update("rsv_in", state="serving")
    reply, why = paired.reserve_pkg_in_bare(6, "DUMMY-fp")
    assert reply == "pkg_bad" and why
    assert paired.reserve_st_body()["pkg"] != {"gen": 6, "fp": "DUMMY-fp"}


def test_the_refusal_names_the_matrix_reason_or_the_missing_data(paired, monkeypatch):
    monkeypatch.setattr(paired, "reserve_directions", lambda: {"in": (False, "DUMMY-why"), "out": (False, "")})
    assert paired.reserve_below_floor_refusal() == "DUMMY-why"
    monkeypatch.setattr(paired, "reserve_directions", lambda: {"in": (True, ""), "out": (True, "")})
    assert paired.reserve_below_floor_refusal() == floor.NO_DATA


def test_unpairing_drops_the_bare_mark(paired):
    paired.reserve_pkg_in_bare(5, "DUMMY-fp")
    paired.reserve_pkg_in_drop()
    assert paired.reserve_st_body()["pkg"] == {"gen": 0, "fp": ""}


# ── канал: живой слушатель ───────────────────────────────────────────────────

@pytest.fixture()
async def server(services, rsv, monkeypatch):
    port = _free_port()
    monkeypatch.setattr(services, "reserve_listen_address",
                        lambda: ("127.0.0.1", port) if services.reserve_link_role() == "inviter" else None)
    monkeypatch.setattr(services, "reserve_acceptor_address", lambda: "127.0.0.1")
    from awgbot.runtime.pairlink.server import PairServer
    srv = PairServer(services)
    monkeypatch.setattr(pairlink, "_link", srv)
    rc.pair_as_inviter(services, rsv)
    await srv.ensure()
    assert srv._bound, "слушатель не поднялся"
    yield srv
    await srv.stop()


async def _open(services, srv, caps: list[str]) -> tuple[_Gw, dict]:
    """Обычная сессия второй стороны с возможностями `caps`: hello → st, первое слово — ping."""
    gw = _Gw(*await asyncio.open_connection(*srv._bound), key=plc.channel_key(services.reserve_channel_secret()))
    await gw.send("hello", {"name": "Beta", "version": "4.2.0", "caps": list(caps), "gen": 0, "ports": [45871],
                            "seen": "", "bot": "beta_vpn_bot", "gw": True})
    first = await gw.recv()
    await gw.send("ping", {"n": "0123456789abcdef"})
    assert (await gw.recv())["t"] == "pong"
    assert await _until(lambda: srv.online)
    return gw, first


async def _next_after(gw: _Gw, probe: str) -> str:
    """Следующее слово второй стороне — после отправленного проверочного `ping`."""
    assert await pairlink.send("ping", {"n": probe})
    return (await gw.recv())["t"]


async def test_the_first_st_of_the_listener_follows_the_caps_of_this_hello(services, server, monkeypatch):
    _peer(services, NEW)                                   # прошлая сессия — новая форма
    seen: list = []
    real = services.reserve_st_body_sent

    def spy(*a, **k):
        seen.append(list(services.reserve_peer_state().get("caps") or []))   # что знает пара в момент сборки
        return real(*a, **k)
    monkeypatch.setattr(services, "reserve_st_body_sent", spy)
    gw, first = await _open(services, server, PRIOR)
    # урезано по возможностям этого hello, хотя в состояние пары они до первого подписанного слова не писались
    assert first["t"] == "st" and first["ready"] is False and "quo1" not in first["caps"], first
    assert seen[0] == NEW, seen
    assert services.reserve_peer_state().get("caps") == PRIOR, "после первого подписанного слова — возможности hello"
    await gw.close()


async def test_silent_words_do_not_reach_a_side_without_id1_and_say_they_went(services, server):
    gw, _first = await _open(services, server, PRIOR)
    for kind in sorted(pairid1.BELOW_FLOOR_SILENT - {"released"}):
        assert await pairlink.send(kind, {}) is True, kind
    assert await _next_after(gw, "fedcba9876543210") == "ping", "запрещённое слово ушло второй стороне без id1"
    assert await pairlink.send_package({"gen": 3, "fp": "DUMMY", "blob": "ab" * 10}) is True
    assert await _next_after(gw, "0011223344556677") == "ping"
    await gw.close()


async def test_silent_words_reach_a_side_with_id1(services, server):
    gw, _first = await _open(services, server, NEW)
    assert await pairlink.send("qmem", {"l": "a"}) is True
    assert (await gw.recv())["t"] == "qmem"
    await gw.close()


async def test_her_package_gets_pkg_ok_and_st_names_it(services, server):
    gw, _first = await _open(services, server, PRIOR)
    for i in range(2):
        await gw.send("pkg", {"gen": 9, "fp": "DUMMY-fp9", "i": i, "n": 2, "blob": "ab" * 32})
    ok = await gw.recv()
    assert (ok["t"], ok["gen"], ok["fp"]) == ("pkg_ok", 9, "DUMMY-fp9"), ok
    st = await gw.recv()
    assert st["t"] == "st" and st["pkg"] == {"gen": 9, "fp": "DUMMY-fp9"}, st
    assert not os.path.exists(package.guest_pkg_path()) and services.reserve_pkg_in_present() is False
    await gw.close()


async def test_her_journal_and_votes_do_not_act_and_the_session_lives(services, server, monkeypatch):
    acted: list[str] = []
    for name in ("reserve_jrn_in", "reserve_quorum_pair_in", "reserve_ask_in", "reserve_ask_no_in"):
        monkeypatch.setattr(services, name, lambda *a, _n=name, **k: acted.append(_n) or [])
    gw, _first = await _open(services, server, PRIOR)
    for kind in ("jev", "jack", "jcnt", "qmem", "qview", "qprobe", "ask", "ask_no"):
        await gw.send(kind, {})                            # тело прежнего выпуска не разбирается вовсе
    await gw.send("ping", {"n": "a1b2c3d4e5f60718"})
    pong = await gw.recv()
    assert (pong["t"], pong["n"]) == ("pong", "a1b2c3d4e5f60718"), "слово стороны без id1 порвало сессию"
    assert acted == [], acted
    await gw.close()


async def test_her_go_req_gets_down_and_my_administrator_hears_of_it(services, server, monkeypatch):
    refused: list[str] = []
    monkeypatch.setattr(services, "reserve_refused_here", lambda why: refused.append(why) or [])
    monkeypatch.setattr(services, "reserve_go_req_in", lambda *a, **k: pytest.fail("go_req дошёл до запуска"))
    gw, _first = await _open(services, server, PRIOR)
    await gw.send("go_req", {"gen": 1, "kind": "button", "ttl": 0})
    down = await gw.recv()
    assert down["t"] == "down" and down["reason"] == services.reserve_below_floor_refusal()
    assert await _until(lambda: refused) and refused[0] == down["reason"]
    await gw.close()


# ── идущий эпизод: возврат в обе стороны ─────────────────────────────────────

async def test_her_users_here_go_back_to_her(services, server, monkeypatch):
    """Её пользователи у меня (начато до обновления): её back_req доходит, реплика уходит ей."""
    services.rsv_update("rsv_in", state="serving")
    asked: list[str] = []
    monkeypatch.setattr(services, "reserve_back_req_in",
                        lambda: asked.append("back_req") or [("send_released", {"gen": 4, "blob": ""})])
    monkeypatch.setattr(services, "reserve_back_in", lambda: asked.append("back") or [("send", "wiped", {})])
    gw, _first = await _open(services, server, PRIOR)
    await gw.send("back_req", {})
    rel = await gw.recv()
    assert (rel["t"], rel["gen"]) == ("released", 4), rel
    await gw.send("back", {})
    assert (await gw.recv())["t"] == "wiped"
    assert asked == ["back_req", "back"]
    await gw.close()


async def test_my_users_there_come_back_from_her(services, server, monkeypatch):
    """Мои пользователи у неё, возврат начат: мой back_req уходит, её реплика доходит, back — ей."""
    services.rsv_update("rsv_out", state="returning", step="back_req")
    got: list[bytes] = []
    monkeypatch.setattr(services, "reserve_released_in", lambda blob: got.append(blob) or [("send", "back", {})])
    gw, _first = await _open(services, server, PRIOR)
    await rsvactions.run([("send", "back_req", {})])
    assert (await gw.recv())["t"] == "back_req"
    await gw.send("released", {"gen": 4, "i": 0, "n": 1, "blob": "abcd"})
    assert (await gw.recv())["t"] == "back"
    assert got == [bytes.fromhex("abcd")]
    await gw.close()


async def test_my_bot_is_not_handed_over_to_a_side_without_id1(services, server):
    services.rsv_update("rsv_out", state="leaving", step="release")
    gw, _first = await _open(services, server, PRIOR)
    assert await pairlink.send_released({"gen": 4, "blob": "abcd"}) is True
    assert await _next_after(gw, "9988776655443322") == "ping"
    await gw.close()
