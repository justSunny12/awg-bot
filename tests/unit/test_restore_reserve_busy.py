"""Восстановление из чата при паре, занятой пользователями: мои пользователи у второго
сервера, его — у меня или ждём правки журнала. Чат отказывает до запуска — при осмотре
присланной копии и первым шагом подготовки после «♻️ Восстановить», — словами резерва,
теми же, что у отказа обновления (ожидание — с действием сторожа терминала); договор —
кодами `reserve_away`, `reserve_hosting`, `reserve_waiting` в том же порядке условий.

Цена ошибки: без проверки в чате человек видит план, жмёт «♻️ Восстановить», бот
отвечает «восстанавливаю», а сторож `awg-bot restore` отказывает уже после этого — и до
человека доходит только «операция прервана», без причины; файл с ключами и скачанный
выпуск копии при этом успевают лечь на диск.
"""
from __future__ import annotations

import json
import os

import pytest

from awgbot.agent.backups import model as bm
from awgbot.agent.kernel.transit import ServiceError
from awgbot.bot.handlers import restore as rs
from awgbot.common import config as cfg
from awgbot.domain.notices import fleet as nf
from awgbot.domain.selfupdate import marks
from awgbot.domain.services import agentports_backups
from awgbot.domain.services.reserve.away import AWAY_REFUSED, HOSTING_REFUSED
from awgbot.domain.services.reserve.journal.tail import C9_WAIT_REFUSED, OWN_TAIL_REFUSED
from awgbot.proto.errors import ApiError
from tests.backupsstand import Stand
from tests.conftest import FakeBot, FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.unit

FP = "aaaaaaaaaaaa"
PEER = "DUMMY"
WHAT = agentports_backups._RESTORE_WHAT


def _why(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


# ── договор на стенде модуля ─────────────────────────────────────────────────

@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path)
    yield s
    s.close()


BUSY = [
    pytest.param("refusal", {"why": bm.AWAY, "peer": PEER}, id="away"),
    pytest.param("refusal", {"why": bm.HOSTING, "peer": PEER}, id="hosting"),
    pytest.param("waiting", {"why": bm.WAITING, "wait": "tail", "peer": PEER}, id="tail"),
    pytest.param("waiting", {"why": bm.WAITING, "wait": "journal", "peer": PEER}, id="journal"),
]


@pytest.mark.parametrize("attr, data", BUSY)
def test_the_inspection_is_refused_with_the_reserve_code_before_the_file_is_read(st, tmp_path, attr, data):
    setattr(st.w, attr, data)
    p = tmp_path / "incoming.bin"
    p.write_bytes(b"DUMMY")
    fd = os.open(p, os.O_RDONLY)
    assert _why(lambda: st.bk.inspect(fd, "x.tgz.enc")) == data
    with pytest.raises(OSError):
        os.fstat(fd)                                            # дескриптор закрыт и при отказе
    assert not list((tmp_path / "backups").glob("restore/pending-*")), "копия отложена, хотя пара занята"
    assert not [c for c in st.w.calls if c[0] == "release_plan"]


def test_the_guest_instance_is_named_before_the_reserve(st, tmp_path):
    st.w.guest, st.w.refusal = True, {"why": bm.AWAY, "peer": PEER}
    p = tmp_path / "incoming.bin"
    p.write_bytes(b"DUMMY")
    assert _why(lambda: st.bk.inspect(os.open(p, os.O_RDONLY), "")) == {"why": bm.GUEST}
    st.bk.stash(FP, b"DUMMY", {"line": "same"}, "")
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.GUEST}


@pytest.mark.parametrize("attr, data", BUSY)
def test_the_preparation_is_refused_before_the_release_and_keeps_the_question(st, attr, data):
    st.bk.stash(FP, b"DUMMY", {"release": {"kind": "up", "version": "4.9.1", "digest": "sha256:DUMMY"}}, "")
    setattr(st.w, attr, data)
    assert _why(lambda: st.bk.restore_prepare(FP)) == data
    assert not [c for c in st.w.calls if c[0] in ("running", "release_plan", "fetch")]
    assert st.bk.stashed(FP) is not None and st.bk.live.ready is None
    assert not (st.root / "backups" / "restore-pending.tgz.enc").exists()


def test_the_install_lock_is_named_before_the_reserve(st):
    st.bk.stash(FP, b"DUMMY", {}, "")
    st.w.install_busy, st.w.refusal = True, {"why": bm.HOSTING, "peer": PEER}
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.INSTALL_BUSY}


def test_a_free_pair_prepares_as_before(st):
    st.bk.stash(FP, b"DUMMY-copy", {"line": "same"}, "")
    st.bk.restore_prepare(FP)
    assert (st.root / "backups" / "restore-pending.tgz.enc").read_bytes() == b"DUMMY-copy"


# ── прежний слой и порт резерва на настоящих сервисах ────────────────────────

def _away(services, monkeypatch, *, away: bool = False, inn: str = "idle") -> None:
    monkeypatch.setattr(services, "reserve_paired", lambda: True)
    monkeypatch.setattr(services, "reserve_peer_name", lambda: PEER)
    monkeypatch.setattr(services, "reserve_away", lambda: away)
    monkeypatch.setattr(services, "reserve_in", lambda: inn)


def _journal(services, monkeypatch) -> None:
    """Ждём журнал второго сервера после «вернуть без резерва» — настоящим отказчиком обновления."""
    _away(services, monkeypatch)
    services.db.set_state("rsv_out", json.dumps({"state": "home", "await_merge": True}))


WORDS = [
    pytest.param(dict(away=True), "away", AWAY_REFUSED.format(name=PEER), {"why": bm.AWAY, "peer": PEER}, id="away"),
    pytest.param(dict(inn="serving"), "away", HOSTING_REFUSED.format(name=PEER), {"why": bm.HOSTING, "peer": PEER},
                 id="hosting"),
    pytest.param({}, "tail", OWN_TAIL_REFUSED.format(name=PEER, what=WHAT),
                 {"why": bm.WAITING, "wait": "tail", "peer": PEER}, id="tail"),
    pytest.param({}, "journal", C9_WAIT_REFUSED.format(name=PEER, what=WHAT),
                 {"why": bm.WAITING, "wait": "journal", "peer": PEER}, id="journal"),
]


def _busy(services, monkeypatch, kw: dict, kind: str) -> None:
    if kind == "journal":
        _journal(services, monkeypatch)
        return
    _away(services, monkeypatch, **kw)
    if kind == "tail":
        monkeypatch.setattr(services, "reserve_tail_blocks", lambda: True)


@pytest.mark.parametrize("kw, kind, words, data", WORDS)
def test_the_previous_layer_refuses_the_inspection_and_the_preparation_with_the_reserve_words(
        services, monkeypatch, kw, kind, words, data):
    _busy(services, monkeypatch, kw, kind)
    assert services.inspect_backup(b"DUMMY", "x.tgz.enc") == {"ok": False, "error": words}
    with pytest.raises(ServiceError) as e:
        services.prepare_restore_release({"release": {"kind": "up", "version": "4.9.1"}})
    assert str(e.value) == words


@pytest.mark.parametrize("kw, kind, words, data", WORDS)
def test_the_contract_over_the_previous_layer_refuses_with_the_reserve_code(services, monkeypatch, kw, kind, words,
                                                                            data, tmp_path):
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    _busy(services, monkeypatch, kw, kind)
    bk = services.agent.backups
    p = tmp_path / "incoming.bin"
    p.write_bytes(b"DUMMY")
    assert _why(lambda: bk.inspect(os.open(p, os.O_RDONLY), "x.tgz.enc")) == data
    services.restore_stash(FP, b"DUMMY", {"line": "same"}, "")
    assert _why(lambda: bk.restore_prepare(FP)) == data
    assert services.restore_stashed(FP) is not None and not getattr(services, "_restore_running", False)


def test_the_wait_word_is_the_one_of_the_terminal_guard():
    """Слова ожидания — с тем действием, которым их строит сторож `awg-bot restore`."""
    from tools import rsvbusy
    assert WHAT in rsvbusy.ACTS


def test_a_free_pair_or_no_pair_has_no_waiting(services, monkeypatch):
    port = agentports_backups._Reserve(services)
    assert port.waiting() is None and port.refuse_if_waiting() is None
    _away(services, monkeypatch)
    assert port.waiting() is None and port.refusal() is None


# ── чат: кнопка и копия через бот шлюза ──────────────────────────────────────

def _cb():
    bot = FakeBot()
    msg = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=bot)
    return FakeCallback(message=msg, user_id=cfg.ADMIN_ID, bot=bot), msg


@pytest.mark.parametrize("kw, kind, words, data", WORDS)
async def test_the_button_says_why_and_launches_nothing(services, monkeypatch, kw, kind, words, data):
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    launched = []
    services.launch_restore = lambda path, release="": launched.append(path)
    services.restore_stash(FP, b"DUMMY", {"line": "same"}, "")
    _busy(services, monkeypatch, kw, kind)
    state = FakeState()
    await state.update_data(restore_fp=FP)
    cb, msg = _cb()
    await rs.run_restore(cb, services, state, FP)
    assert [s[1] for s in msg.sent if s[0] == "answer"] == [nf.restore_not_launched(words)]
    assert launched == [] and not services._restore_running
    assert services.restore_stashed(FP) is not None, "вопрос закрыт, хотя восстановление не начиналось"
    assert not (cfg.BACKUP_DIR / services.RESTORE_PENDING).exists()


async def test_a_copy_from_the_gateway_bot_is_refused_with_the_reserve_words(services, monkeypatch):
    _away(services, monkeypatch, away=True)
    got = await rs.relay_restore(FakeBot(), services, FakeState(), b"DUMMY", "x.tgz.enc")
    assert got == AWAY_REFUSED.format(name=PEER)
