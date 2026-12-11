"""Порт канала: сторож перечитывает юнит обвязки живьём только при смене порта в выжимке обхода `gw.host`
(`conf_seen`) и на первом взгляде процесса; юнит не прочитался — следующий такт читает снова.

Цена ошибки: чтение юнита на каждом такте — ход к службе хоста на каждом шаге пробы жизни сервера впустую; смена
порта в выжимке не замечена — сессия висит на прежнем порту, пока сервер его слушает, и теряет канал; порт выжимки
принят за порт юнита — клиент, сам переподключившийся на новый порт, рвётся по старой выжимке.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import link as wlink
from awgbot.proto.errors import ApiError

from ._make import WATCH

DOWN = ApiError("unavailable", {"via": "core", "why": "connect"})


def _env_reads(ch) -> int:
    return len(ch.scene.host.calls_of("env"))


def _looked(ch, port: int = 8799):
    """Сессия на порту из юнита, сторож уже взглянул на неё один раз."""
    ch.scene.port = port
    srv = ch.open()
    assert srv.peer.port == port
    ch.st.tick(WATCH)
    return srv


def test_watch_ticks_without_a_port_change_do_not_read_the_unit(ch):
    srv = _looked(ch)
    reads = _env_reads(ch)
    for _ in range(5):
        ch.advance(1)
        ch.st.tick(WATCH)
    assert _env_reads(ch) == reads, "сторож читает юнит на каждом такте"
    ch.mark()
    assert not srv.peer.closed and ch.net.count() == 1


def test_the_first_look_of_the_process_reads_the_unit(ch):
    ch.scene.port = 8799
    ch.open()
    reads = _env_reads(ch)
    ch.st.tick(WATCH)
    assert _env_reads(ch) == reads + 1


def test_a_new_port_in_the_walk_rereads_the_unit_and_redials(ch):
    srv = _looked(ch)
    ch.scene.port = 8800                             # документ сменил порт, обход это увидел
    ch.st.tick(WATCH)
    assert srv.peer.wait_closed(), "смена порта в выжимке обхода не замечена"
    assert ch.net.wait_dials(2) and ch.net.dials[1][1] == 8800, ch.net.dials
    ch.open()


def test_a_walk_port_change_with_the_same_unit_port_reads_once_and_keeps_the_session(ch):
    srv = _looked(ch)
    reads = _env_reads(ch)
    ch.scene.walk_port = 8800                        # выжимка сменилась, а юнит — тот же, что у сессии
    ch.st.tick(WATCH)
    assert _env_reads(ch) == reads + 1
    ch.st.tick(WATCH)
    assert _env_reads(ch) == reads + 1, "та же выжимка — юнит перечитан снова"
    ch.mark()
    assert not srv.peer.closed and ch.net.count() == 1


def test_an_unread_unit_keeps_the_look_and_the_next_tick_reads_again(ch):
    srv = _looked(ch)
    ch.scene.port = 8800
    ch.scene.host.reset("env").raises("env", DOWN)
    ch.st.tick(WATCH)
    ch.mark()
    assert not srv.peer.closed, "«не узнать» сочтено сменой порта"
    ch.scene.host.reset("env").answer_with("env", ch.scene._env)
    ch.st.tick(WATCH)
    assert srv.peer.wait_closed(), "юнит, не прочитанный прошлым тактом, не перечитан"
    assert ch.net.wait_dials(2) and ch.net.dials[1][1] == 8800, ch.net.dials


def test_an_unread_walk_summary_reads_the_unit_on_every_tick(ch):
    srv = _looked(ch)
    ch.scene.host.reset("conf_seen").raises("conf_seen", DOWN)
    reads = _env_reads(ch)
    ch.st.tick(WATCH)
    ch.st.tick(WATCH)
    assert _env_reads(ch) == reads + 2
    ch.scene.port = 8800
    ch.st.tick(WATCH)
    assert srv.peer.wait_closed(), "без выжимки смена порта в юните не замечена"


def test_a_session_redialled_on_its_own_to_the_new_port_survives_an_old_walk(ch):
    _looked(ch)
    ch.scene.walk_port = 8799                        # обход ещё не видел нового порта
    ch.scene.port = 8800
    srv = ch.reopen()                                # сервер закрыл сессию — шлюз сам пошёл на новый порт
    assert srv.peer.port == 8800
    ch.st.tick(WATCH)
    ch.mark()
    assert not srv.peer.closed, "сессия на верном порту порвана по старой выжимке"


def test_the_first_look_reads_the_unit_when_the_walk_summary_is_unread(ch):
    ch.scene.port = 8799
    ch.scene.host.reset("conf_seen").raises("conf_seen", DOWN)
    ch.open()
    reads = _env_reads(ch)
    ch.st.tick(WATCH)
    assert _env_reads(ch) == reads + 1, "первый взгляд без выжимки не прочитал юнит"


def test_a_session_on_the_default_port_after_an_unread_unit_is_moved_back_by_the_same_walk(ch):
    """Юнит не прочитался при переподключении — клиент сел на порт по умолчанию; выжимка та же, но сессия не на
    порту прошлого чтения — сторож читает юнит и переподключает."""
    _looked(ch, 8800)
    ch.scene.host.reset("env").raises("env", DOWN)
    srv = ch.reopen()
    assert srv.peer.port == wlink.DEFAULT_PORT
    ch.scene.host.reset("env").answer_with("env", ch.scene._env)
    ch.st.tick(WATCH)
    assert srv.peer.wait_closed(), "сессия на порту по умолчанию пережила такт при той же выжимке"
    assert ch.net.wait_dials(3) and ch.net.dials[-1][1] == 8800, ch.net.dials


def test_a_unit_port_changed_and_back_between_walks_is_not_caught_once_the_watch_saw_the_session(ch):
    """Ограничение: юнит A → B → A между обходами, выжимка всё время A; сессия сама ушла на B, и такт (открытие
    сессии его будит) прочитал юнит B — память совпала с сессией. Возврат юнита на A выжимку не меняет: такт юнит
    больше не читает, сессия остаётся на B, пока сервер слушает прежний порт (срок прежнего порта у сервера)."""
    _looked(ch, 8799)
    ch.scene.walk_port = 8799
    ch.scene.port = 8800
    srv = ch.reopen()
    assert srv.peer.port == 8800
    ch.st.tick(WATCH)                                # такт после открытия: юнит 8800 — сессия на месте
    reads = _env_reads(ch)
    ch.scene.port = 8799
    ch.st.tick(WATCH)
    ch.mark()
    assert _env_reads(ch) == reads and not srv.peer.closed and ch.net.count() == 2
