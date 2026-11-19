"""Действия автоматов над ключами (`Keys.execute`, `Call(KeysRenew | KeysNewK | KeysForeign | KeysExposed)`):
исход `effect:keys{KeysDone}`, идемпотентность по ключу, секреты вне исходов, отказов и событий.

Цена ошибки: повтор действия после перезапуска (движок исполняет «не меньше одного раза»), выпустивший второе
поколение, — пакет и ящики у второго сервера на поколение позади, окно без данных для переезда; путь домой «без
моего `go`», не сменивший `M`, — второй сервер, собравший ключ точками или кодом, читает все следующие пакеты;
путь домой после переезда кнопкой, сменивший `M`, — лишняя смена ящиков и окно без данных; ключ или код в теле
события, отказа или исхода — секрет в журнале переходов и в очереди событий.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair.keys.model import (EV_DONE, KeysDone, KeysError, KeysExposed, KeysForeign, KeysNewK,
                                                  KeysRenew)
from tests5.reserve.pair_keys import _make as M


@pytest.fixture
def paired(tmp_path) -> M.Rig:
    rig = M.make(tmp_path)
    rig.init()
    return rig


def _done(ev: Event) -> KeysDone:
    assert isinstance(ev, Event) and ev.kind == EV_DONE, f"исход действия не `{EV_DONE}`: {ev!r}"
    assert isinstance(ev.body, KeysDone), f"тело исхода не KeysDone: {ev.body!r}"
    return ev.body


# ── каждое действие: имя и тело исхода ───────────────────────────────────────

@pytest.mark.parametrize("code", [False, True])
def test_renew_action_gives_a_new_generation(paired, code):
    before = paired.keys.info()
    done = _done(paired.keys.execute(KeysRenew(why="foreign_open", code=code), "out:ep1:3:0"))
    assert done.op == "renew" and done.renewed is True
    assert done.gens == paired.keys.info() and done.gens.m == before.m + 1
    assert done.gens.code == before.code + (1 if code else 0), "код сменился не по признаку `code`"


@pytest.mark.parametrize("why", ["back", "settle"])
def test_new_k_action_gives_a_new_k_of_the_same_m(paired, why):
    before, k0 = paired.keys.info(), paired.keys.k()
    done = _done(paired.keys.execute(KeysNewK(why=why), "back:ep1:5:0"))
    assert done.op == "new_k" and done.renewed is True, "новый K не назван сменой поколения"
    assert done.gens == paired.keys.info() and done.gens.m == before.m and done.gens.k > before.k
    assert paired.keys.k() != k0


def test_foreign_without_my_go_makes_a_new_generation_and_keeps_the_code(paired):
    """Пакет открывали без моего `K` («`go` я не отдавал»: `own_go = False`) — новое поколение; не по коду — код
    прежний."""
    before, code0 = paired.keys.info(), paired.keys.code()
    done = _done(paired.keys.execute(KeysForeign(own_go=False, by_code=False), "back:ep1:7:0"))
    assert done.op == "foreign" and done.renewed is True
    assert done.gens.m == before.m + 1 and done.gens.code == before.code
    assert paired.keys.code() == code0, "открытие по точкам сменило код"


def test_foreign_by_code_changes_the_code_too(paired):
    before, code0 = paired.keys.info(), paired.keys.code()
    done = _done(paired.keys.execute(KeysForeign(own_go=False, by_code=True), "back:ep1:7:0"))
    assert done.renewed is True and done.gens.code == before.code + 1
    assert paired.keys.code() != code0, "переезд по коду, а код прежний"


def test_foreign_with_the_exposure_mark_makes_a_new_generation_and_drops_the_mark(paired):
    """`go` отдавал я, но вторая сторона сказала, что знала мой `M` (отметка) — новое поколение всё равно."""
    before, code0 = paired.keys.info(), paired.keys.code()
    paired.keys.mark("share", "foreign_open")
    done = _done(paired.keys.execute(KeysForeign(own_go=True, by_code=False), "back:ep1:7:0"))
    assert done.renewed is True and done.gens.m == before.m + 1, "отметка Exposure не сменила поколение"
    assert paired.keys.marked() is None
    assert done.gens.code == before.code and paired.keys.code() == code0, "отметка по точкам сменила код"


def test_foreign_with_the_code_mark_changes_the_code_too(paired):
    """Отметка «по коду»: вторая сторона знала прямую кода — с новым поколением и новый код, хотя `by_code` нет."""
    before, code0 = paired.keys.info(), paired.keys.code()
    paired.keys.mark("code", "foreign_open")
    done = _done(paired.keys.execute(KeysForeign(own_go=True, by_code=False), "back:ep1:7:0"))
    assert done.renewed is True and done.gens.code == before.code + 1 and paired.keys.code() != code0


def test_foreign_by_code_alone_with_my_go_changes_nothing(paired):
    """`by_code` — только о том, менять ли код вместе с поколением: пакет открывали моим `K` и отметки нет —
    ничего."""
    before, code0 = paired.keys.info(), paired.keys.code()
    done = _done(paired.keys.execute(KeysForeign(own_go=True, by_code=True), "back:ep1:7:0"))
    assert done.renewed is False and done.gens == before and paired.keys.code() == code0


def test_foreign_with_neither_reason_changes_nothing(paired):
    """`go` отдавал я и отметки нет — прямая цела: ничего (`renewed = False`)."""
    before, m0, k0 = paired.keys.info(), paired.keys.m(), paired.keys.k()
    done = _done(paired.keys.execute(KeysForeign(own_go=True, by_code=False), "back:ep1:7:0"))
    assert done.op == "foreign" and done.renewed is False
    assert done.gens == before and paired.keys.m() == m0 and paired.keys.k() == k0


def test_exposed_action_answers_with_its_outcome(paired):
    done = _done(paired.keys.execute(KeysExposed(by="share", m_gen=4), "in:ep2:4:0"))
    assert done.op == "exposed" and done.renewed is False and done.gens == paired.keys.info()


@pytest.mark.parametrize("by", ["share", "code"])
def test_exposed_action_marks_the_generation_it_carries(paired, by):
    """Резерв: действие несёт поколение `M` основы из принятого пакета — оно и уходит основе частью `st.exposed`;
    своих ключей действие не трогает."""
    before = paired.keys.info()
    paired.keys.execute(KeysExposed(by=by, m_gen=7), "in:ep2:4:0")
    ex = paired.keys.exposed()
    assert ex is not None and getattr(ex, by) == 7, f"st.exposed не называет поколение из действия: {ex}"
    assert paired.keys.info() == before and paired.keys.marked() is None


def test_exposed_action_without_a_package_marks_nothing(paired):
    """Пакета основы нет (`m_gen = 0`) — называть нечего."""
    paired.keys.execute(KeysExposed(by="code", m_gen=0), "in:ep2:4:0")
    assert paired.keys.exposed() is None


def test_exposed_action_for_a_newer_package_moves_the_mark(paired):
    paired.keys.execute(KeysExposed(by="share", m_gen=3), "in:ep2:4:0")
    paired.keys.execute(KeysExposed(by="share", m_gen=4), "in:ep3:4:0")
    assert paired.keys.exposed().share == 4, "отметка осталась о прежнем пакете"


# ── повтор того же ключа ─────────────────────────────────────────────────────

@pytest.mark.parametrize("op", [KeysRenew(why="renewed", code=True), KeysNewK(why="back"),
                                KeysForeign(own_go=False, by_code=True)], ids=["renew", "new_k", "foreign"])
def test_the_same_key_again_gives_the_same_outcome_and_no_second_generation(paired, op):
    first = paired.keys.execute(op, "out:ep9:2:0")
    gens, m1, k1, code1 = paired.keys.info(), paired.keys.m(), paired.keys.k(), paired.keys.code()
    again = paired.keys.execute(op, "out:ep9:2:0")
    assert again == first, "повтор того же ключа отдал другой исход"
    assert (paired.keys.info(), paired.keys.m(), paired.keys.k(), paired.keys.code()) == (gens, m1, k1, code1), \
        "повтор того же ключа вырастил поколение"


def test_the_same_key_after_a_restart_is_still_a_repeat(paired):
    """Движок исполняет действие «не меньше одного раза»: после перезапуска процесса тот же ключ приходит снова, и
    поколение не растёт второй раз."""
    first = paired.keys.execute(KeysRenew(why="foreign_open", code=False), "back:ep3:4:0")
    gens = paired.keys.info()
    keys = paired.rebuilt()
    again = keys.execute(KeysRenew(why="foreign_open", code=False), "back:ep3:4:0")
    assert again == first and keys.info() == gens, "повтор после перезапуска выпустил второе поколение"


def test_a_new_key_is_a_new_action(paired):
    paired.keys.execute(KeysNewK(why="back"), "back:ep1:1:0")
    k1 = paired.keys.info().k
    paired.keys.execute(KeysNewK(why="back"), "back:ep2:1:0")
    assert paired.keys.info().k > k1, "другой ключ идемпотентности принят за повтор"


# ── секреты не выходят наружу ────────────────────────────────────────────────

def test_outcomes_carry_no_secrets(paired):
    texts: list[str] = []
    secrets: list[str] = []
    for n, op in enumerate([KeysRenew(why="renewed", code=True), KeysNewK(why="back"),
                            KeysForeign(own_go=False, by_code=True), KeysExposed(by="code", m_gen=1)]):
        texts.append(repr(paired.keys.execute(op, f"out:ep{n}:1:0")))
        secrets += paired.secrets()
    secrets = [s for s in secrets if len(s) >= 8]
    for text in texts:
        leaked = [s for s in secrets if s in text]
        assert not leaked, f"исход действия несёт секрет: {text}"


def test_keys_emit_no_events_at_all():
    """Ключи событий не выпускают: «код сменён» — у кворума по смене поколения прямой кода, «смени токен DNS» — у
    перехода автомата по исходу `effect:keys` (там факт автоматической записи и транзакция перехода). Сборке
    очередь событий не передаётся вовсе — двойного уведомления и события мимо транзакции перехода не бывает."""
    import inspect
    from awgbot.agent.reserve.pair.keys import build
    params = inspect.signature(build.build).parameters
    assert "events" not in params and "dns_auto" not in params, f"сборке ключей передают выпуск событий: {params}"


def test_refusals_carry_no_secrets(paired):
    """Отказ ключей — кодом: ни ключа, ни кода, ни точки в тексте отказа."""
    secrets = [s for s in paired.secrets() if len(s) >= 8]
    box = paired.keys.code_box()
    refusals: list[KeysError] = []
    try:
        paired.keys.open(b"DUMMY-not-an-envelope")
    except KeysError as e:
        refusals.append(e)
    try:
        M.boxes().by_code(paired.keys.code(), bytes.fromhex(box.point), b"DUMMY-not-a-box" * 4)
    except KeysError as e:
        refusals.append(e)
    try:
        M.boxes().by_code(M.tampered(paired.keys.code()), bytes.fromhex(box.point), bytes.fromhex(box.box))
    except KeysError as e:
        refusals.append(e)
    assert len(refusals) == 3, "порча не дала отказа"
    for e in refusals:
        text = repr(e) + str(e) + repr(e.args)
        assert not [s for s in secrets if s in text], f"отказ {e.fault} несёт секрет: {text}"
