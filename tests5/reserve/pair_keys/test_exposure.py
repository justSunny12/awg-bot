"""Отметка «текущий `M` мог стать известен второй стороне» (`reserve/pair/keys`): у основы — `mark`, `marked`,
`exposed_in`; у резерва — `exposed_mark`, `exposed`.

Цена ошибки: «по точкам» поверх «по коду», понизившее отметку, — путь домой меняет `M`, но оставляет код, который
второй сервер знает; слово резерва о прежнем поколении, снова поставившее отметку после смены, — поколения крутятся
на каждом `st`, второй сервер без ящиков; смена поколения прямо в `exposed_in` посреди отъезда — пакет у второго
сервера под ключом, которого основа уже не знает, пока он несёт её пользователей.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.pair.keys.model import Exposure
from awgbot.agent.wire.pair.st import StExposed
from tests5.reserve.pair_keys import _make as M


@pytest.fixture
def paired(tmp_path) -> M.Rig:
    rig = M.make(tmp_path)
    rig.init()
    return rig


# ── отметка основы ───────────────────────────────────────────────────────────

def test_a_mark_names_the_current_generation_and_the_moment(paired):
    paired.clock.shift(minutes=3)
    assert paired.keys.mark("share", "foreign_open") is True
    ex = paired.keys.marked()
    assert ex == Exposure(by="share", why="foreign_open", gen=paired.keys.info().m, at=paired.clock.moment()), \
        f"отметка не о нынешнем поколении: {ex}"


def test_code_over_share_is_a_change_and_stays_code(paired):
    paired.keys.mark("share", "foreign_open")
    assert paired.keys.mark("code", "foreign_open") is True, "«по коду» поверх «по точкам» — не смена"
    assert paired.keys.marked().by == "code"


def test_share_over_code_changes_nothing(paired):
    """`by` не понижается."""
    paired.keys.mark("code", "foreign_open")
    assert paired.keys.mark("share", "foreign_open") is False, "«по точкам» поверх «по коду» — смена"
    assert paired.keys.marked().by == "code", "отметка понизилась до «по точкам»"


def test_the_same_mark_again_is_not_a_change(paired):
    paired.keys.mark("share", "foreign_open")
    assert paired.keys.mark("share", "foreign_open") is False


def test_marking_does_not_change_the_generation(paired):
    before, m0 = paired.keys.info(), paired.keys.m()
    paired.keys.mark("code", "foreign_open")
    assert paired.keys.info() == before and paired.keys.m() == m0, "отметка сама сменила поколение"


# ── слово второй стороны `st.exposed` у основы ───────────────────────────────

def test_st_exposed_about_my_current_generation_marks_and_waits(paired):
    """Отметка ставится, а новое поколение — не здесь: в ходе и в отъезде отметка ждёт пути домой, дома без хода
    поколение сменит действие автомата по факту `marked`."""
    before, m0 = paired.keys.info(), paired.keys.m()
    assert paired.keys.exposed_in(StExposed(share=before.m)) is True
    assert paired.keys.marked() is not None and paired.keys.marked().by == "share"
    assert paired.keys.info() == before and paired.keys.m() == m0, "слово второй стороны сменило поколение сразу"


def test_st_exposed_by_code_wins_over_share(paired):
    gen = paired.keys.info().m
    assert paired.keys.exposed_in(StExposed(share=gen, code=gen)) is True
    assert paired.keys.marked().by == "code", "код и точки сразу — отметка «по точкам»"


def test_st_exposed_by_code_after_share_raises_the_mark(paired):
    gen = paired.keys.info().m
    paired.keys.exposed_in(StExposed(share=gen))
    assert paired.keys.exposed_in(StExposed(code=gen)) is True
    assert paired.keys.marked().by == "code"


def test_st_exposed_repeated_is_not_set_again(paired):
    gen = paired.keys.info().m
    paired.keys.exposed_in(StExposed(share=gen))
    assert paired.keys.exposed_in(StExposed(share=gen)) is False, "то же слово второй стороны — снова «поставлена»"


@pytest.mark.parametrize("ex", [None, StExposed(), StExposed(share=0)], ids=["none", "empty", "zero"])
def test_st_without_my_generation_marks_nothing(paired, ex):
    assert paired.keys.exposed_in(ex) is False
    assert paired.keys.marked() is None


def test_st_exposed_about_an_older_generation_marks_nothing(paired):
    old = paired.keys.info().m
    paired.keys.renew("gateway_removed", code=False)
    assert paired.keys.exposed_in(StExposed(share=old, code=old)) is False, "слово о прежнем поколении — отметка"
    assert paired.keys.marked() is None


def test_one_new_generation_per_episode(paired):
    """Новое поколение снимает отметку, и то же слово второй стороны (о прежнем поколении) больше не совпадает:
    второй смены за эпизод нет."""
    gen = paired.keys.info().m
    paired.keys.exposed_in(StExposed(share=gen))
    paired.keys.renew("foreign_open", code=False)
    assert paired.keys.marked() is None, "новое поколение не сняло отметку"
    assert paired.keys.exposed_in(StExposed(share=gen)) is False, "давнее слово поставило отметку снова"
    assert paired.keys.marked() is None


# ── сторона резерва ──────────────────────────────────────────────────────────

def test_reserve_side_has_nothing_to_say_at_first(paired):
    assert paired.keys.exposed() is None


@pytest.mark.parametrize("by", ["share", "code"])
def test_reserve_side_marks_the_generation_of_the_primary_once(paired, by):
    assert paired.keys.exposed_mark(by, 3) is True
    assert paired.keys.exposed_mark(by, 3) is False, "то же поколение второй раз — снова отметка"
    ex = paired.keys.exposed()
    assert isinstance(ex, StExposed) and getattr(ex, by) == 3, f"st.exposed не называет поколение основы: {ex}"


def test_reserve_side_mark_does_not_touch_my_own_keys(paired):
    before, m0, k0 = paired.keys.info(), paired.keys.m(), paired.keys.k()
    paired.keys.exposed_mark("code", 5)
    assert (paired.keys.info(), paired.keys.m(), paired.keys.k()) == (before, m0, k0)
    assert paired.keys.marked() is None, "знание о ключе основы стало отметкой о своём ключе"
