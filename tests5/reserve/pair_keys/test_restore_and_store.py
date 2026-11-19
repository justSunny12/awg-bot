"""Записи ключей пары и восстановление из копии (`reserve/pair/keys`): что идёт в копию, что видит сервер после
восстановления, отказ замка базы, чтения без фиксаций, форма аварийного кода и ящика кода.

Цена ошибки: прямая кода, уехавшая в копию, — восстановленный сервер считает ящик кода целым, кворум не заводит
нового кода, а у второго сервера ящик другого поколения: аварийный код в беде не открывает ничего; поток, застрявший
«внутри транзакции» после отказа замка, — его записи не фиксируются до перезапуска, поколение ключа теряется молча;
чтение, фиксирующее пустую транзакцию, — будит чужие такты на каждом экране; код не в точке x = 255 или ящик не той
формы — процесс открытия на втором сервере не собирает ключ из кода, выданного этим.
"""
from __future__ import annotations

import hashlib
import sqlite3

import pytest
from nacl.secret import SecretBox

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.pair.keys.model import CODE_X, RESERVE_X, KeysError, KeysRenew
from awgbot.common import shamir
from awgbot.proto import owners
from tests5.reserve.pair_keys import _make as M

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CBOX_PERSON = b"awgbot-rsv-mc-v1"            # форма ключа ящика кода, общая для всех выпусков пары


@pytest.fixture
def paired(tmp_path) -> M.Rig:
    rig = M.make(tmp_path)
    rig.init()
    return rig


def _restored(rig: M.Rig) -> None:
    """Сервер восстановлен из копии: ключей состояния, которые реестр не пускает в копию, в базе нет."""
    reg = owners.load()
    out = [k.form for k in reg.state if k.table == "st_reserve" and k.backup == "out" and k.exact]
    with rig.kernel.tx(immediate=True, owner="reserve"):
        for key in out:
            rig.state.delete(key)


# ── что идёт в копию ─────────────────────────────────────────────────────────

def test_the_code_record_does_not_go_into_the_backup_and_the_keys_do():
    reg = owners.load()
    code, keys = reg.find_state("rsv_code", table="st_reserve"), reg.find_state("rsv_keys", table="st_reserve")
    assert code is not None and code.owner == "agent.reserve", "у записи кода нет владельца-резерва"
    assert code.backup == "out", "прямая и ящик аварийного кода едут в резервную копию"
    assert code.secret and code.replica != "in", "запись кода — не секрет или едет второму серверу"
    assert keys is not None and keys.backup != "out", "ключи переезда не идут в копию"


# ── после восстановления из копии ────────────────────────────────────────────

def test_after_a_restore_there_is_no_code_box_and_no_code(paired):
    gens = paired.keys.info()
    _restored(paired)
    assert paired.keys.code_box() is None, "после восстановления ящик кода «есть» — кворум не заведёт новый код"
    assert paired.keys.code() == "", "после восстановления показан код, которого второй сервер не откроет"
    assert paired.keys.info() == gens, "восстановление тронуло ключи переезда, а не только запись кода"


def test_after_a_restore_renew_restored_makes_a_new_code_box(paired):
    before = paired.keys.info()
    code0 = paired.keys.code()
    _restored(paired)
    gens = paired.keys.renew("restored", code=True)
    box, code = paired.keys.code_box(), paired.keys.code()
    assert box is not None and box.gen == gens.m and code and code != code0, "после восстановления нет нового кода"
    assert gens.code > before.code, "поколение прямой кода после восстановления пошло заново"
    assert M.boxes().by_code(code, bytes.fromhex(box.point), bytes.fromhex(box.box)) == paired.keys.m()


def test_after_a_restore_any_new_generation_brings_a_new_code(paired):
    """Прямой кода нет — новое поколение по любой причине заводит и её: ящик кода без прямой не собрать."""
    before = paired.keys.info()
    _restored(paired)
    gens = paired.keys.renew("gateway_removed", code=False)
    assert paired.keys.code_box() is not None and gens.code == before.code + 1


def test_after_a_restore_shown_is_empty(paired):
    paired.keys.shown_put(paired.clock.moment())
    _restored(paired)
    assert paired.keys.shown() is None


# ── замок базы ───────────────────────────────────────────────────────────────

def test_after_a_refused_lock_the_thread_commits_as_before(tmp_path):
    rig = M.make(tmp_path, busy_ms=50)
    rig.init()
    before = rig.keys.info()
    holder = sqlite3.connect(rig.kernel.path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(KeysError) as e:
            rig.keys.renew("renewed", code=True)
        assert e.value.fault == "store", "отказ замка — не отказ записи кодом"
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert rig.keys.info() == before
    gens = rig.keys.renew("renewed", code=True)
    other = Kernel(rig.kernel.path)                       # второе соединение видит только зафиксированное
    try:
        seen = M.build_keys(other, State(other, "st_reserve", owner="reserve", strict=True), rig.host, rig.store,
                            rig.clock.clock).info()
    finally:
        other.close()
    assert seen == gens, "после отказа замка запись не зафиксирована"


def test_a_change_holds_the_write_lock_from_its_first_read(tmp_path):
    """«Прочитал — изменил — записал» держит замок записи с первого чтения: пока новое поколение собирается из
    прочитанного, второй писатель в базу не войдёт и поколение другого потока не затрёт."""
    import secrets
    rig = M.make(tmp_path)
    rig.init()
    tried: list[str] = []

    def rand(n: int) -> bytes:
        if not tried:                                     # первый вызов — внутри изменения, после чтения
            other = sqlite3.connect(rig.kernel.path, timeout=0, isolation_level=None)
            try:
                other.execute("BEGIN IMMEDIATE")
                other.execute("ROLLBACK")
                tried.append("entered")
            except sqlite3.OperationalError:
                tried.append("locked")
            finally:
                other.close()
        return secrets.token_bytes(n)

    from awgbot.agent.reserve.pair.keys import build
    keys = build.build(rig.kernel, rig.state, rig.host, rig.store, rig.clock.clock, guest_k=None, rand=rand)
    keys.renew("renewed", code=False)
    assert tried == ["locked"], "второй писатель вошёл в базу посреди «прочитал — изменил — записал»"


# ── чтения ничего не фиксируют ───────────────────────────────────────────────

def test_reads_and_a_repeated_action_commit_nothing(paired):
    paired.keys.execute(KeysRenew(why="renewed", code=False), "out:ep1:1:0")
    n = paired.kernel.commits
    paired.keys.execute(KeysRenew(why="renewed", code=False), "out:ep1:1:0")
    for read in (paired.keys.m, paired.keys.k, paired.keys.info, paired.keys.code, paired.keys.code_box,
                 paired.keys.shown, paired.keys.marked, paired.keys.exposed):
        read()
    assert paired.kernel.commits == n, "чтение или повтор действия зафиксировали транзакцию"


# ── форма кода и ящика кода ──────────────────────────────────────────────────

def _code_point(code: str) -> bytes:
    """Точка кода по его форме: 28 знаков Crockford base32 = 128 бит точки и 12 бит контрольной суммы."""
    n = 0
    for ch in M.squeeze(code).upper():
        n = (n << 5) | _CROCKFORD.index(ch)
    return (n >> 12).to_bytes(16, "big")


def test_the_code_is_the_point_at_255_of_the_line_through_the_peer_point(paired):
    """Код — точка x = 255 прямой, точка второго сервера — x = 1: прямая через них даёт ключ ящика кода, ящик —
    SecretBox (нонс 24 + шифротекст) с `M` внутри. Так его собирает процесс открытия любого выпуска пары."""
    box = paired.keys.code_box()
    mc = shamir.recover((RESERVE_X, bytes.fromhex(box.point)), (CODE_X, _code_point(paired.keys.code())))
    key = hashlib.blake2b(mc, digest_size=32, person=_CBOX_PERSON).digest()
    assert SecretBox(key).decrypt(bytes.fromhex(box.box)) == paired.keys.m(), "код не в точке 255 прямой кода"
    wrong = shamir.recover((RESERVE_X, bytes.fromhex(box.point)), (CODE_X - 1, _code_point(paired.keys.code())))
    with pytest.raises(Exception):
        SecretBox(hashlib.blake2b(wrong, digest_size=32, person=_CBOX_PERSON).digest()).decrypt(
            bytes.fromhex(box.box))
