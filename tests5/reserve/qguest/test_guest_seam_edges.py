"""Края шва «открыть сокет самому»: ответчик без шва, перечитанный план, вторая линия, закрытие посреди открытия;
свой сокет без опций и без утечки дескриптора; швы имён и справки через сборку целиком.

Цена ошибки: ответчик, собранный без службы хоста и без шва, молча не открывает сокет никогда; клон второй линии
отвечает на пробы не своей линии; отказ привязки оставляет дескриптор на каждый повтор; события гостя уходят без
имён серверов, а ответы — без справки.
"""
from __future__ import annotations

import logging
import socket

import pytest

from awgbot.agent.reserve.quorum import guest_build
from awgbot.agent.reserve.quorum.responder import Responder
from awgbot.agent.reserve.quorum.sock_model import PLAN_S
from awgbot.agent.traffic.model import Live
from awgbot.agent.wire.quorum.addrs import node_addr
from awgbot.proto.types import Addr4, Port
from tests5.reserve.qsock import _make as sock_make
from tests5.reserve.qsock._make import PORT, reply_to

from ._make import LOGGER, ME, PEER, SRC_PORT, T, TIE, build, codes, lines, resp

SOCKET = ("dgram.adopt", "dgram.close")


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


# ── ответчик со швом ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("missing", ["host", "peers", "both"])
def test_without_the_seam_the_host_and_the_peers_are_required(missing):
    """Цена ошибки: ответчик без шва и без службы хоста собирается и молча не открывает сокет никогда."""
    rig = sock_make.make(voters=False)
    host = None if missing in ("host", "both") else rig.host
    peers = None if missing in ("peers", "both") else rig.peers
    with pytest.raises(ValueError):
        Responder(rig.lead, host, peers, rig._net, rig.clock.monotonic, rig._ifindex)
    assert rig.nets == 1, "шов датаграмм отказавшей сборке не создаётся"


def test_the_reread_plan_asks_no_interface_and_keeps_the_socket(caplog):
    """Цена ошибки: гость на каждом чтении плана спрашивает индекс интерфейса, которого у его сокета нет, и по
    чужому индексу открывает сокет заново."""
    rig, spy = resp()
    rig.turn()
    rig.shift(PLAN_S)
    rig.turn()
    assert rig.count("lead.st_part") == 2, "план не перечитан"
    assert rig.count("ifindex") == 0 and rig.count("peers.ifaces") == 0
    assert rig.count("dgram.close") == 0 and len(spy.calls) == 1 and codes(caplog) == ["resp_open"]


def test_the_other_line_serves_the_probes_of_its_own_line_only():
    """Цена ошибки: клон линии `b` считает пробы линии `a`, а пробы своей линии отбрасывает."""
    rig, _spy = resp(line="b")
    rig.probe("a", l="a")
    rig.turn()
    assert rig.count("lead.probe_in") == 0 and rig.sent() == []
    p = rig.probe("b1", 2, l="b")
    rig.turn()
    assert rig.args("lead.probe_in") == [{"p": p}]
    assert rig.sent() == [(reply_to(p).encode(), (node_addr("b", "b1"), SRC_PORT))]


def test_close_while_the_seam_opens_the_socket_leaves_none_behind(caplog):
    """Цена ошибки: сокет, открытый своим швом поверх закрытия, остаётся жить после остановки задачи и держит порт."""
    rig, spy = resp()

    def closing(addr: Addr4, port: Port):
        if not spy.calls:
            rig.responder.close()
        return spy(addr, port)

    rig.responder = Responder(rig.lead, None, None, rig._net, rig.clock.monotonic, rig._ifindex, opener=closing)
    rig.probe("a1")
    rig.turn()
    assert rig.names(*SOCKET) == ["dgram.close", "dgram.adopt", "dgram.close"], "принятый после close сокет закрыт"
    assert rig.count("lead.probe_in") == 0 and codes(caplog) == [], "открытым такой сокет не считается"
    rig.turn()
    assert len(spy.calls) == 2 and codes(caplog) == ["resp_open"], "следующий оборот открывает сразу"
    p = rig.probe("a1", 2)
    rig.turn()
    assert rig.args("lead.probe_in") == [{"p": p}] and len(rig.sent()) == 1


def test_close_after_a_refusal_of_the_seam_drops_the_retry_term(caplog):
    """Цена ошибки: перезапущенная задача гостя ждёт срока повтора, назначенного отказом до остановки."""
    rig, spy = resp()
    spy.fail = OSError("DUMMY")
    rig.turn()
    rig.responder.close()
    spy.fail = None
    rig.turn()
    assert len(spy.calls) == 2 and codes(caplog) == ["resp_sock", "resp_open"]


# ── оборот над стороной гостя ────────────────────────────────────────────────
def test_a_failed_term_step_is_named_once_and_the_turns_fence_later(tmp_path, caplog):
    """Цена ошибки: отказ писателя роли в срок лишения роняет долгую задачу, и гость пишет без кворума, пока его
    не перезапустят."""
    rig = build(tmp_path, epoch=0).lead()
    rig.net.on_recv = lambda t: rig.shift(t) if t > 0 else None      # время идёт, пока шов ждёт пробу
    term = T.yes_window_s + T.down_s
    rig.role_fail = True
    start = rig.clock.monotonic()
    for _ in range(int(4 * term) + 8):
        if rig.clock.monotonic() - start >= term + 2:
            break
        rig.turn()
    assert rig.clock.monotonic() - start >= term + 2, "время стенда не шло"
    assert rig.state() == "leading" and rig.data().fenced is None
    failed = lines(caplog, "sock_turn")
    assert len(failed) == 1 and failed[0][1] == "due", "сбой срока назван раз на эпизод"
    rig.role_fail = False
    mended = rig.clock.monotonic()
    for _ in range(int(4 * term) + 8):
        if rig.state() == "fenced" or rig.clock.monotonic() - mended >= term:
            break
        rig.turn()
    assert rig.state() == "fenced" and rig.roles[-1][0] == "fenced", "ограждение приходит оборотами, без такта"


# ── свой сокет ───────────────────────────────────────────────────────────────
class _Sock:
    def __init__(self, world: "_World", family: int, kind: int) -> None:
        self.world, self.kind = world, (family, kind)
        self.bound: tuple[str, int] | None = None
        self.closed = 0
        self.detached = 0
        self.options: list[tuple[object, ...]] = []

    def bind(self, at: tuple[str, int]) -> None:
        self.bound = at
        if self.world.error is not None:
            raise self.world.error

    def setsockopt(self, *args: object) -> None:
        self.options.append(args)

    def close(self) -> None:
        self.closed += 1

    def detach(self) -> int:
        self.detached += 1
        return 55


class _World:
    """Подставной модуль сокетов для сборки гостя: каждый созданный сокет записан, привязка отказывает по слову
    теста."""
    AF_INET = socket.AF_INET
    SOCK_DGRAM = socket.SOCK_DGRAM

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.made: list[_Sock] = []

    def socket(self, family: int, kind: int) -> _Sock:
        self.made.append(_Sock(self, family, kind))
        return self.made[-1]


@pytest.mark.parametrize("error", [OSError("DUMMY"), RuntimeError("DUMMY")])
def test_a_refused_bind_closes_the_socket_and_lets_the_error_out(monkeypatch, error):
    """Цена ошибки: пока адреса клона на интерфейсе нет, каждый повтор открытия оставляет за собой дескриптор."""
    world = _World(error)
    monkeypatch.setattr(guest_build, "socket", world)
    with pytest.raises(type(error)) as caught:
        guest_build.open_udp(Addr4("192.0.2.7"), Port(PORT))
    (sock,) = world.made
    assert caught.value is error and sock.closed == 1 and sock.detached == 0


def test_the_socket_is_bound_to_the_named_address_without_options_and_given_whole(monkeypatch):
    """Цена ошибки: ответчик клона слушает все адреса зоны либо делит порт с другим сокетом; дескриптор, отданный
    шву, закрыт вместе с объектом сокета."""
    world = _World()
    monkeypatch.setattr(guest_build, "socket", world)
    fd = guest_build.open_udp(Addr4("192.0.2.7"), Port(PORT))
    (sock,) = world.made
    assert int(fd) == 55 and sock.kind == (socket.AF_INET, socket.SOCK_DGRAM)
    assert sock.bound == ("192.0.2.7", PORT) and sock.options == []
    assert sock.detached == 1 and sock.closed == 0


# ── швы имён и справки через сборку целиком ──────────────────────────────────
class _Traffic:
    def live(self) -> Live:
        return Live(online=2, flowing=True)


def test_the_build_passes_both_name_seams_to_the_events(tmp_path):
    """Цена ошибки: о ничьей вокруг гостя человек видит буквы линий вместо имён серверов."""
    rig = build(tmp_path, epoch=0).word(members=("a", "b", "a1"))
    rig.see("a", "a1")
    rig.quo.tick()
    for _ in range(T.tie_s // 15 + 2):
        rig.shift(15)
        rig.see("a")
        rig.see("a1", w="uns")
        rig.quo.tick()
    (said,) = rig.told(TIE)
    assert said.fields["me"] == ME and said.fields["peer"] == PEER


def test_the_build_passes_the_traffic_seam_to_the_replies(tmp_path):
    """Цена ошибки: голосующие линии не видят, несёт ли гость пользователей."""
    rig = build(tmp_path, epoch=0)
    rig.traffic = _Traffic()
    rig.restart().word()
    at = rig.clock.moment()
    rig.probe("a")
    rig.turn()
    ((reply, _to),) = rig.replies()
    assert reply is not None and reply.i is not None
    assert (reply.i.hs, reply.i.flow, reply.i.at) == (2, True, at)
