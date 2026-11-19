"""Когда пакет пора собирать (`Package.due`, `mark`, отметка правки по коммиту ядра): пара и сессия, где пользователи,
отправка в пути, отступ отвергнутого, пачка правок, плановый срок со сдвигом, `st` второй стороны.

Цена ошибки: пакет на каждую правку — шторм шифротекста в канале; пакет строго по часам — маячок; пакет, пока мои
пользователи у второго сервера, — новое поколение сбивает возврат; отвергнутый пакет без отступа — вечный цикл
отказов; подтверждение, съевшее правку после сборки, — у второго сервера навсегда устаревшие данные до следующей
правки; откатанная запись, поставившая отметку, — лишний пакет; второй сервер, потерявший пакет, о котором основа
думает «подтверждён», — авария без данных для переезда.
"""
from __future__ import annotations

from awgbot.agent.reserve.fsm.views import OutView, PairView
from awgbot.agent.reserve.model import PKG_MIN
from awgbot.agent.reserve.package.model import BATCH_S, RETRY_MAX_S, SENDING_STALE_S, TIMER_JITTER, PkgBuilt
from awgbot.agent.wire.pair.st import StPkg
from awgbot.agent.wire.pair.words import PkgBad, PkgOk
from tests5.reserve.package import _make as M


def confirmed(rig: M.Rig) -> PkgBuilt:
    """Пакет собран, ушёл и подтверждён вторым сервером; отметки правки нет."""
    built = rig.package.build(force=True)
    assert built is not None and rig.package.send() is True
    rig.package.word_in(PkgOk(gen=built.gen, fp=built.fp))
    return built


def in_flight(rig: M.Rig) -> PkgBuilt:
    built = rig.package.build(force=True)
    assert built is not None and rig.package.send() is True
    return built


def due_after(rig: M.Rig, seconds: float) -> bool:
    rig.clock.shift(seconds=seconds)
    return bool(rig.package.due())


# ── пачка правок ─────────────────────────────────────────────────────────────

def test_a_mark_makes_the_package_due_not_earlier_than_the_batch(a):
    confirmed(a)
    a.package.mark()
    assert due_after(a, BATCH_S - 1) is False, "пакет собирается раньше, чем пачка правок набралась"
    assert due_after(a, 2) is True, "после отметки правки пакет так и не собирается"


def test_without_a_pair_or_a_live_session_nothing_is_due(a):
    confirmed(a)
    a.package.mark()
    a.up = False
    assert due_after(a, BATCH_S + 1) is False, "сессии нет, а пакет «пора собирать»"
    a.up = True
    a.set_view(PairView, state="none", confirmed=False)
    a.keys_put(None, None, (0, 0), "")
    assert a.package.due() is False, "пары нет, а пакет «пора собирать»"


def test_while_my_users_are_at_the_peer_nothing_is_due_but_the_pkg_step_of_a_move_is(a):
    confirmed(a)
    a.package.mark()
    a.set_view(OutView, state="away")
    assert due_after(a, BATCH_S + 1) is False, "пользователи у второго сервера, а пакет собирается"
    a.set_view(OutView, state="preparing", step="pkg", episode=M.EPISODE)
    assert a.package.due() is True, "шаг `pkg` переезда, а пакет не собирается"


def test_due_writes_nothing(a):
    confirmed(a)
    a.package.mark()
    a.clock.shift(seconds=BATCH_S + 1)
    before = a.kernel.commits
    for _ in range(3):
        a.package.due()
    assert a.kernel.commits == before, "чтение «пора ли» записало в базу"


# ── отправка в пути, подтверждение, отказ ───────────────────────────────────

def test_a_package_in_flight_blocks_the_next_until_it_is_stale(a):
    confirmed(a)
    a.package.mark()
    a.clock.shift(seconds=BATCH_S + 1)
    in_flight(a)
    a.package.mark()
    assert due_after(a, BATCH_S + 1) is False, "второй пакет собирается, пока первый без ответа"
    assert due_after(a, SENDING_STALE_S) is True, "пакет без ответа не признан несостоявшимся"


def test_a_confirmation_drops_the_mark_made_before_the_build(a):
    confirmed(a)
    a.package.mark()
    a.clock.shift(seconds=BATCH_S + 1)
    built = in_flight(a)
    a.package.word_in(PkgOk(gen=built.gen, fp=built.fp))
    assert due_after(a, BATCH_S + 1) is False, "правка уже уехала, а пакет собирается снова"


def test_a_write_made_after_the_build_is_not_swallowed_by_the_confirmation(a):
    confirmed(a)
    a.package.mark()
    a.clock.shift(seconds=BATCH_S + 1)
    built = in_flight(a)
    a.clock.shift(seconds=1)
    a.package.mark()                                  # правка после сборки, пока пакет в пути
    a.package.word_in(PkgOk(gen=built.gen, fp=built.fp))
    assert due_after(a, BATCH_S + 1) is True, "подтверждение съело правку, сделанную после сборки"


def test_a_confirmation_of_another_package_changes_nothing(a):
    confirmed(a)
    a.package.mark()
    a.clock.shift(seconds=BATCH_S + 1)
    built = in_flight(a)
    sent_before = a.package.sent()
    a.package.word_in(PkgOk(gen=built.gen + 5, fp=built.fp))
    assert a.package.sent() == sent_before, "чужое подтверждение записано как своё"
    assert all(e.body.gen != built.gen + 5 for e in a.events_of("pkg:ok")), \
        "автомату сказано о подтверждении чужого пакета"
    assert due_after(a, BATCH_S + 1) is False, "чужое подтверждение сняло отправку в пути"


def test_a_rejected_package_is_retried_with_a_doubling_delay_up_to_the_ceiling(a):
    confirmed(a)
    a.package.mark()
    a.clock.shift(seconds=BATCH_S + 1)
    delay = BATCH_S
    for _ in range(8):
        built = in_flight(a)
        a.package.word_in(PkgBad(gen=built.gen, code="store"))
        if delay < RETRY_MAX_S:
            assert due_after(a, delay - 1) is False, f"повтор отвергнутого раньше отступа {delay} с"
            assert due_after(a, 2) is True, f"повтор отвергнутого не наступил после отступа {delay} с"
        else:
            assert due_after(a, RETRY_MAX_S + 1) is True, "отступ повтора перерос потолок"
        delay = min(delay * 2, RETRY_MAX_S)


def test_a_send_without_a_session_waits_as_a_rejected_one(a):
    confirmed(a)
    a.package.mark()
    a.clock.shift(seconds=BATCH_S + 1)
    a.package.build(force=True)
    a.up = False
    assert a.package.send() is False, "сессии нет, а отправка названа состоявшейся"
    a.up = True
    assert due_after(a, BATCH_S - 1) is False, "несостоявшаяся отправка повторяется без отступа"
    assert due_after(a, 2) is True


# ── отметка правки по коммиту ядра ───────────────────────────────────────────

def test_a_committed_data_write_marks_a_package(a):
    confirmed(a)
    a.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    assert due_after(a, BATCH_S - 1) is False
    assert due_after(a, 2) is True, "правка данных не поставила отметку"


def test_a_rolled_back_write_marks_nothing(a):
    confirmed(a)
    a.rolled_back("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    assert due_after(a, BATCH_S + 1) is False, "откатанная запись поставила отметку"


def test_a_counters_write_marks_nothing(a):
    confirmed(a)
    with a.kernel.tx(owner="toy") as cur:
        cur.execute("INSERT INTO toy_dec(name) VALUES ('rx')")
        a.kernel.note("counters")                     # писатель счётчиков отмечает вид после своей записи
    assert due_after(a, BATCH_S + 1) is False, "опрос счётчиков ставит пакет"


def test_with_the_journal_a_data_write_marks_nothing(aj):
    confirmed(aj)
    aj.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")
    assert due_after(aj, BATCH_S + 1) is False, "при журнале правка базы ставит пакет, хотя едет событием"


# ── плановый срок и `st` второй стороны ──────────────────────────────────────

def test_the_timer_stays_within_forty_percent_of_the_setting(a):
    confirmed(a)
    period = PKG_MIN.default * 60
    assert due_after(a, period * (1 - TIMER_JITTER) - 5) is False, "плановый пакет раньше нижней границы срока"
    assert due_after(a, period * 2 * TIMER_JITTER + 10) is True, "плановый пакет не собирается после верхней границы"


def test_a_peer_that_names_another_package_than_the_confirmed_one_gets_the_mark_again(a):
    built = confirmed(a)
    a.peer = M.peer_st(StPkg(gen=built.gen, fp=built.fp))
    assert due_after(a, BATCH_S + 1) is False, "второй сервер держит подтверждённый, а пакет собирается"
    a.peer = M.peer_st(StPkg(gen=0, fp=""))
    a.package.due()
    assert due_after(a, BATCH_S + 1) is True, "второй сервер потерял подтверждённый пакет, а основа молчит"
