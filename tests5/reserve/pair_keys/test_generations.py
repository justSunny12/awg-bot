"""Поколения ключей переезда (`reserve/pair/keys`): первое поколение, новое поколение `M`, новый `K`, удаление,
аварийный код и его показ.

Цена ошибки: новое поколение `M` без нового `K` или со старым ящиком — второй сервер, знавший прежние ключи, читает
все следующие пакеты; смена кода там, где её быть не должно (смена `M` по точкам, новый `K` после возврата), —
администратор хранит код, который уже не подходит, и в аварии вводит его зря; смена, легшая мимо отката перехода, —
пакет и ключи разных поколений у двух сторон; ключи без пары после удаления — пакет собирается для никого.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.pair.keys.model import CodeBox, Gens, KeysError, K_LEN, M_LEN
from tests5.reserve.pair_keys import _make as M


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    return M.make(tmp_path)


@pytest.fixture
def paired(rig) -> M.Rig:
    rig.init()
    return rig


# ── ключей нет ───────────────────────────────────────────────────────────────

def test_without_keys_reads_say_nothing(rig):
    """Пары не было: пакет не собирается, код не показывается — ни одного «пустого» ключа вместо отсутствующего."""
    k = rig.keys
    assert (k.m(), k.k()) == (None, None), "ключей нет, а чтение отдало ключ"
    assert k.gens() == (0, 0)
    info = k.info()
    assert (info.m, info.k, info.code) == (0, 0, 0), f"поколения без ключей не нулевые: {info}"
    assert k.code() == "", "без ключей отдан аварийный код"
    assert k.code_box() is None
    assert k.marked() is None and k.exposed() is None


@pytest.mark.parametrize("call", [
    lambda k: k.renew("renewed", code=False),
    lambda k: k.renew("renewed", code=True),
    lambda k: k.new_k("back"),
    lambda k: k.shares((1, 2), 2),
    lambda k: k.seal(b"DUMMY-plain"),
], ids=["renew", "renew_code", "new_k", "shares", "seal"])
def test_without_keys_the_changes_refuse_with_none(rig, call):
    with pytest.raises(KeysError) as e:
        call(rig.keys)
    assert e.value.fault == "none", f"отказ без ключей не тем кодом: {e.value.fault}"
    assert rig.keys.gens() == (0, 0), "отказ всё же завёл ключи"


# ── первое поколение ─────────────────────────────────────────────────────────

def test_init_makes_m_k_the_code_line_and_the_code_box(rig):
    gens = rig.init()
    assert isinstance(gens, Gens) and gens == rig.keys.info(), "ответ init — не нынешние поколения"
    assert gens.m >= 1 and gens.k >= 1 and gens.code >= 1, f"первое поколение нулевое: {gens}"
    m, k = rig.keys.m(), rig.keys.k()
    assert isinstance(m, bytes) and len(m) == M_LEN, "M не 16 байт"
    assert isinstance(k, bytes) and len(k) == K_LEN, "K не 32 байта"
    assert rig.keys.gens() == (gens.m, gens.k)
    assert rig.keys.marked() is None, "у первого поколения уже есть отметка"
    box = rig.keys.code_box()
    assert isinstance(box, CodeBox) and box.gen == gens.m and box.mf == gens.mf, "ящик кода не этого поколения"
    assert box.point and box.box


def test_the_code_is_seven_groups_of_four(paired):
    code = paired.keys.code()
    assert [len(g) for g in M.groups(code)] == [4] * 7, "аварийный код не 7 групп по 4 знака"


def test_init_lands_only_with_the_pairing_commit(rig):
    rig.rolled_back(rig.keys.init)
    assert rig.keys.m() is None and rig.keys.gens() == (0, 0), "откат сопряжения оставил ключи"


def test_init_again_replaces_the_previous_keys(paired):
    """Пара была (ключи остались) — новое сопряжение кладёт новые ключи, а не продолжает прежние."""
    m0, k0, code0 = paired.keys.m(), paired.keys.k(), paired.keys.code()
    paired.init()
    assert paired.keys.m() != m0 and paired.keys.k() != k0, "новое сопряжение оставило прежние M и K"
    assert paired.keys.code() != code0, "новое сопряжение оставило прежний код"


def test_m_print_is_an_open_short_fingerprint_of_m(paired):
    m = paired.keys.m()
    mf = paired.keys.m_print(m)
    assert mf == paired.keys.info().mf, "отпечаток в поколениях — не отпечаток нынешнего M"
    assert 0 < len(mf) <= 16 and all(c in "0123456789abcdef" for c in mf.lower()), f"отпечаток не hex ≤ 16: {mf}"
    assert mf == paired.keys.m_print(m), "отпечаток одного M разный"
    assert paired.keys.m_print(bytes(M_LEN)) != mf
    assert m.hex() not in mf


# ── новое поколение M ────────────────────────────────────────────────────────

def test_renew_without_code_changes_m_k_and_the_code_box_but_keeps_the_code(paired):
    k = paired.keys
    before = k.info()
    m0, k0, code0, box0 = k.m(), k.k(), k.code(), k.code_box()
    gens = k.renew("gateway_removed", code=False)
    assert gens == k.info()
    assert gens.m == before.m + 1, "поколение M не выросло на одно"
    assert k.m() != m0 and k.k() != k0, "новое поколение M без нового K"
    assert gens.mf != before.mf
    assert gens.code == before.code and k.code() == code0, "смена M по держателю точки сменила код"
    box = k.code_box()
    assert box is not None and box.gen == gens.m and box.box != box0.box, "ящик кода прежнего поколения"
    assert M.boxes().by_code(code0, bytes.fromhex(box.point), bytes.fromhex(box.box)) == k.m(), \
        "прежний код с новым ящиком не открывает новый M"


def test_renew_with_code_changes_the_code_line_and_the_code(paired):
    k = paired.keys
    before, code0, box0 = k.info(), k.code(), k.code_box()
    gens = k.renew("renewed", code=True)
    assert gens.m == before.m + 1 and gens.code == before.code + 1, f"поколения после смены кода: {gens}"
    code = k.code()
    assert code and code != code0, "«сменить код» оставил прежний код"
    box = k.code_box()
    assert box is not None and box.point != box0.point, "новая прямая кода, а точка второго сервера прежняя"
    assert M.boxes().by_code(code, bytes.fromhex(box.point), bytes.fromhex(box.box)) == k.m()
    with pytest.raises(KeysError) as e:
        M.boxes().by_code(code0, bytes.fromhex(box.point), bytes.fromhex(box.box))
    assert e.value.fault == "seal", "прежний код открыл ящик новой прямой"


@pytest.mark.parametrize("why", ["renewed", "gateway_removed", "gateway_replaced", "foreign_open", "restored"])
def test_every_reason_of_a_new_generation_drops_the_exposure_mark(paired, why):
    paired.keys.mark("share", "foreign_open")
    paired.keys.renew(why, code=why in ("renewed", "restored"))
    assert paired.keys.marked() is None, f"{why}: новое поколение не сняло отметку"


@pytest.mark.parametrize("code", [False, True], ids=["same_code", "new_code"])
def test_every_new_generation_clears_the_moment_the_code_was_shown(paired, code):
    """Момент показа кода — о текущем поколении: новое поколение `M` (с новым кодом и без) его очищает."""
    at = paired.clock.moment()
    paired.keys.shown_put(at)
    assert paired.keys.shown() == at
    paired.keys.renew("gateway_replaced" if not code else "renewed", code=code)
    assert paired.keys.shown() is None, "после нового поколения код всё ещё считается показанным"


def test_a_new_generation_by_an_action_clears_the_moment_the_code_was_shown(paired):
    from awgbot.agent.reserve.pair.keys.model import KeysForeign
    paired.keys.shown_put(paired.clock.moment())
    paired.keys.execute(KeysForeign(own_go=False, by_code=False), "back:ep1:1:0")
    assert paired.keys.shown() is None


def test_new_k_keeps_the_moment_the_code_was_shown(paired):
    at = paired.clock.moment()
    paired.keys.shown_put(at)
    paired.keys.new_k("back")
    assert paired.keys.shown() == at, "новый K без нового поколения M стёр отметку показа"


def test_restored_server_gets_a_new_code_and_a_code_box(paired):
    """После восстановления из копии (ящика кода нет) кворум зовёт `renew("restored", code=True)`: новый код и ящик
    кода этого поколения."""
    before = paired.keys.info()
    gens = paired.keys.renew("restored", code=True)
    box = paired.keys.code_box()
    assert gens.code == before.code + 1 and box is not None and box.gen == gens.m


def test_renew_in_the_callers_transaction_lands_only_with_its_commit(paired):
    before, m0 = paired.keys.info(), paired.keys.m()
    paired.rolled_back(lambda cur: paired.keys.renew("foreign_open", code=True, cur=cur))
    assert paired.keys.info() == before and paired.keys.m() == m0, "откат перехода оставил новое поколение"
    paired.committed(lambda cur: paired.keys.renew("foreign_open", code=False, cur=cur))
    assert paired.keys.info().m == before.m + 1


# ── новый K ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("why", ["back", "settle"])
def test_new_k_changes_only_k(paired, why):
    k = paired.keys
    before, m0, k0, code0, box0 = k.info(), k.m(), k.k(), k.code(), k.code_box()
    gens = k.new_k(why)
    assert gens == k.info()
    assert k.k() != k0 and len(k.k()) == K_LEN, "после возврата K прежний"
    assert gens.k > before.k, "поколение K не выросло"
    assert (gens.m, gens.mf, gens.code) == (before.m, before.mf, before.code), "новый K сменил M или код"
    assert k.m() == m0 and k.code() == code0 and k.code_box() == box0, "новый K тронул M, код или ящик кода"


def test_new_k_in_the_callers_transaction_lands_only_with_its_commit(paired):
    k0 = paired.keys.k()
    paired.rolled_back(lambda cur: paired.keys.new_k("back", cur))
    assert paired.keys.k() == k0, "откат возврата оставил новый K"


# ── удаление пары ────────────────────────────────────────────────────────────

def test_drop_removes_the_keys_with_the_unpairing_commit(paired):
    m0 = paired.keys.m()
    paired.rolled_back(paired.keys.drop)
    assert paired.keys.m() == m0, "откат удаления пары стёр ключи"
    paired.committed(paired.keys.drop)
    assert paired.keys.m() is None and paired.keys.gens() == (0, 0) and paired.keys.code() == "", \
        "ключи пережили удаление пары"


# ── аварийный код ────────────────────────────────────────────────────────────

def test_code_renew_gives_the_new_code_in_its_own_transaction(paired):
    before, code0 = paired.keys.info(), paired.keys.code()
    code = paired.keys.code_renew("renewed")
    assert code == paired.keys.code() and code != code0, "«сменить код» отдал не нынешний код"
    assert paired.keys.info().code == before.code + 1 and paired.keys.info().m == before.m + 1


def test_shown_is_empty_until_put(paired):
    assert paired.keys.shown() is None
    paired.clock.shift(minutes=5)
    at = paired.clock.moment()
    paired.keys.shown_put(at)
    assert paired.keys.shown() == at


def test_the_code_generation_tells_the_quorum_about_a_new_code(paired):
    """О новом коде администратору говорит кворум — по смене поколения прямой кода в `info()`: оно растёт ровно с
    каждой сменой кода и не растёт без неё."""
    c0 = paired.keys.info().code
    paired.keys.renew("gateway_removed", code=False)
    assert paired.keys.info().code == c0, "поколение прямой кода выросло без смены кода"
    paired.keys.code_renew("renewed")
    assert paired.keys.info().code == c0 + 1


# ── доли ключа кворума ───────────────────────────────────────────────────────

def test_shares_change_nothing_stored(paired):
    before, m0, code0 = paired.keys.info(), paired.keys.m(), paired.keys.code()
    paired.keys.shares((1, 2, 3), 2)
    assert (paired.keys.info(), paired.keys.m(), paired.keys.code()) == (before, m0, code0), \
        "доли кворума тронули ключи"
