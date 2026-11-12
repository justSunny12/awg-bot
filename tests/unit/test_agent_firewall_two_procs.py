"""Проба фильтра входа из двух процессов над одной базой: бот и команда
терминала держат каждый свой экземпляр модуля файервола агента со своим
соединением к одной базе и ходят к одной службе хоста.

Переплетения задаются крючками: перед или после названной операции службы
хоста у одного процесса и перед записью его настроек выполняется действие
другого процесса — так подставляется «соседний процесс в окне».

Цена ошибки: откат или выключение, поданные в окне чужого подтверждения, а в
итоге фильтр с непроверенным списком принят — человеку сказано «отменено», а
вход заперт; вторая проба, подменившая пробную таблицу первой, — проверяют
одно, подтверждают другое; итог, отданный двум получателям, — два сообщения в
чате, потерянный — сообщение с кнопкой отката висит вечно; бот, своей сверкой
обрывающий пробу терминала без причины, — сужение с терминала не подтвердить.
"""
from __future__ import annotations

from typing import Callable

import pytest

from awgbot.agent.firewall import model as m
from awgbot.agent.firewall.ops import Firewall, Ports
from awgbot.agent.kernel.db import Kernel
from awgbot.proto.errors import ApiError
from tests.fwstand import Stand

pytestmark = pytest.mark.unit

A, B, C = "203.0.113.7", "198.51.100.0/24", "192.0.2.10"


class _Core:
    """Порт службы хоста одного процесса над общей подставной: крючки до и после операции (разовые)."""

    def __init__(self, real) -> None:
        self.real = real
        self.before: dict[str, Callable[[], None]] = {}
        self.after: dict[str, Callable[[], None]] = {}

    def _do(self, op: str, *args):
        hook = self.before.pop(op, None)
        if hook is not None:
            hook()
        got = getattr(self.real, op)(*args)
        hook = self.after.pop(op, None)
        if hook is not None:
            hook()
        return got

    def host_put(self, spec):
        return self._do("host_put", spec)

    def host_try(self, spec, seconds):
        return self._do("host_try", spec, seconds)

    def host_try_end(self):
        return self._do("host_try_end")

    def host_state(self):
        return self._do("host_state")


class _Settings:
    """Настройки одного процесса над общими: крючок перед записью (разовый)."""

    def __init__(self, real) -> None:
        self.real = real
        self.before_put: Callable[[], None] | None = None

    def allow(self):
        return self.real.allow()

    def enabled(self):
        return self.real.enabled()

    def put(self, *, allow=None, enabled=None):
        hook, self.before_put = self.before_put, None
        if hook is not None:
            hook()
        self.real.put(allow=allow, enabled=enabled)


class _Proc:
    """Процесс: своё соединение с базой, свой модуль, свои крючки."""

    def __init__(self, st: Stand, actor: str, *, busy_ms: int = 2000) -> None:
        self.kernel = Kernel(st.path, busy_timeout_ms=busy_ms)
        self.core = _Core(st.core)
        self.settings = _Settings(st.settings)
        self.fw = Firewall(self.kernel, clock=st.clock, actor=lambda: actor,
                           ports=Ports(core=self.core, sources=st.src, settings=self.settings, host=st.host,
                                       conf=lambda: st.conf, resolve=lambda name: []))


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "fw.db")
    yield stand
    stand.close()


@pytest.fixture()
def bot(st):
    p = _Proc(st, "telegram:7")
    yield p
    p.kernel.close()


@pytest.fixture()
def term(st):
    p = _Proc(st, "cli:root")
    yield p
    p.kernel.close()


def _why(e: pytest.ExceptionInfo) -> object:
    return e.value.data.get("why")


def _on(st: Stand, p: _Proc, *allow: str) -> None:
    """Фильтр включён со списком `allow`, таблица принята."""
    st.settings.list, st.settings.on = list(allow), True
    assert p.fw.sync() == "applied"


def _spec(p: _Proc, *allow: str):
    """Таблица с фильтром и этим списком — как её ставит модуль."""
    return p.fw.spec(allow=list(allow), filter=True).host


def _untold(*procs: _Proc) -> list[list[int]]:
    return [[e.id for e in p.fw.tick()] for p in procs]


# ── начали в одном процессе, подтвердили в другом ───────────────────────────

@pytest.mark.parametrize("starter,confirmer,channel", [("term", "bot", "terminal"), ("bot", "term", "chat")],
                         ids=["terminal-then-chat", "chat-then-terminal"])
def test_a_trial_started_in_one_process_is_confirmed_by_the_other(st, request, starter, confirmer, channel):
    first, second = request.getfixturevalue(starter), request.getfixturevalue(confirmer)
    trial = first.fw.trial_start([A], 60)
    assert second.fw.trial() == trial, "второй процесс не видит пробу первого"
    end = second.fw.confirm(trial.id)
    assert (end.id, end.outcome, end.by.channel) == (trial.id, "confirmed", channel)
    assert (st.settings.list, st.settings.on) == ([A], True)
    assert st.core.accepted == _spec(first, A) and st.core.until is None, "принята не та таблица, что пробовали"
    assert first.fw.trial() is None and first.fw.last().outcome == "confirmed", "первый не видит закрытую запись"
    assert _untold(first, second) == [[], []], "итог, отданный подтверждением, отдаёт ещё и такт"


def test_a_rollback_after_a_confirm_from_the_other_process_rolls_nothing_back(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    assert term.fw.confirm(trial.id).outcome == "confirmed"
    got = bot.fw.rollback(trial.id)
    assert not got.fresh and got.end.outcome == "confirmed", "поздний откат выдан за новый итог"
    assert (st.settings.list, st.settings.on) == ([A], True) and st.core.accepted == _spec(bot, A), \
        "поздний откат тронул подтверждённый фильтр"
    assert _untold(bot, term) == [[], []]


def test_a_confirm_after_a_rollback_from_the_other_process_applies_nothing(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    assert bot.fw.rollback(trial.id).end.outcome == "rolled"
    puts = len(st.settings.puts)
    with pytest.raises(ApiError) as e:
        term.fw.confirm(trial.id)
    assert _why(e) == m.TRIAL_GONE and e.value.data.get("outcome") == "rolled"
    assert len(st.settings.puts) == puts and st.core.accepted == _spec(term, A, B), "подтверждение после отката записало"


# ── откат и подтверждение наперегонки ───────────────────────────────────────

def test_a_rollback_inside_the_confirm_window_after_the_settings_wins_and_restores_them(st, bot, term):
    """Подтверждение терминала записало настройки, таблицу ещё не ставило; бот откатывает."""
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    got: list = []

    def rollback() -> None:
        if st.settings.on and st.settings.list == [A]:
            st.settings.watch = None
            got.append(bot.fw.rollback(trial.id))
    st.settings.watch = rollback
    end = term.fw.confirm(trial.id)
    st.settings.watch = None
    (rb,) = got
    assert rb.fresh and rb.end.outcome == "rolled" and end.outcome == "rolled", (rb, end)
    assert (st.settings.list, st.settings.on) == ([A, B], True), "отмена оставила настройки подтверждения"
    assert st.core.live() == _spec(term, A, B), "после отмены в ядре не прежняя таблица"
    assert _untold(bot, term) == [[], []]


def test_a_rollback_before_the_confirm_writes_its_mark_leaves_nothing_written(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    term.core.after["host_state"] = lambda: bot.fw.rollback(trial.id)
    with pytest.raises(ApiError) as e:
        term.fw.confirm(trial.id)
    assert _why(e) == m.TRIAL_GONE and e.value.data.get("outcome") == "rolled"
    assert (st.settings.list, st.settings.on) == ([A, B], True) and st.core.live() == _spec(term, A, B)
    assert _untold(bot, term) == [[], []]


def test_a_rollback_between_the_confirm_mark_and_its_settings_does_not_end_up_with_the_filter(st, bot, term):
    """Подтверждение терминала поставило отметку и ещё не записало настройки; бот
    откатывает. Итог один на оба процесса — и он должен совпасть с тем, что стоит:
    «отменено» при принятой таблице с пробуемым списком запирает вход."""
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    got: list = []
    term.settings.before_put = lambda: got.append(bot.fw.rollback(trial.id))
    end = term.fw.confirm(trial.id)
    (rb,) = got
    assert rb.end.outcome == end.outcome, (rb.end.outcome, end.outcome)
    if end.outcome == "rolled":
        assert (st.settings.list, st.settings.on) == ([A, B], True), \
            "итог «отменена», а настройки — пробуемого списка"
        assert st.core.accepted == _spec(term, A, B), "итог «отменена», а принята таблица пробы"
    else:
        assert (st.settings.list, st.settings.on) == ([A], True) and st.core.accepted == _spec(term, A)


def test_a_confirm_inside_the_rollback_window_wins_and_the_rollback_says_it_late(st, bot, term):
    """Откат бота проверил пробу и ещё не снял её; терминал подтверждает целиком."""
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    got: list = []
    bot.core.before["host_try_end"] = lambda: got.append(term.fw.confirm(trial.id))
    rb = bot.fw.rollback(trial.id)
    (end,) = got
    assert end.outcome == "confirmed" and rb.end.outcome == "confirmed", (end, rb)
    assert not rb.fresh, "итог подтверждения откат отдал как свой — второе сообщение"
    assert (st.settings.list, st.settings.on) == ([A], True) and st.core.accepted == _spec(term, A)
    assert _untold(bot, term) == [[], []]


# ── выключение и сверка бота в окне пробы терминала ─────────────────────────

def test_switching_off_in_the_chat_ends_the_terminal_trial_and_the_terminal_sees_it_closed(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60, "admin")
    off = bot.fw.disable()
    assert off.trial is not None and off.trial.outcome == "rolled" and off.trial.ended_by == m.By("chat", "")
    assert (st.settings.list, st.settings.on) == ([A, B], False) and not st.core.live().filter
    assert term.fw.trial() is None
    with pytest.raises(ApiError) as e:
        term.fw.confirm(trial.id)
    assert _why(e) == m.TRIAL_GONE and e.value.data.get("outcome") == "rolled"
    late = term.fw.rollback(trial.id)
    assert not late.fresh and late.end.outcome == "rolled", "итог выключения отдан терминалу второй раз"
    assert _untold(bot, term) == [[], []]


def test_switching_off_inside_the_confirm_window_after_the_settings_leaves_the_filter_off(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    got: list = []

    def off() -> None:
        if st.settings.on and st.settings.list == [A]:
            st.settings.watch = None
            got.append(bot.fw.disable())
    st.settings.watch = off
    end = term.fw.confirm(trial.id)
    st.settings.watch = None
    (o,) = got
    assert o.trial is not None and o.trial.outcome == "rolled" and end.outcome == "rolled", (o, end)
    assert (st.settings.list, st.settings.on) == ([A, B], False), "выключение пропало под подтверждением"
    assert not st.core.live().filter and not st.core.accepted.filter
    assert _untold(bot, term) == [[], []]


def test_switching_off_between_the_confirm_mark_and_its_settings_leaves_the_filter_off(st, bot, term):
    """Человек выключил фильтр в чате, пока терминал подтверждал: после выключения
    фильтр не включается обратно ни в настройках, ни в ядре."""
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    got: list = []
    term.settings.before_put = lambda: got.append(bot.fw.disable())
    end = term.fw.confirm(trial.id)
    (o,) = got
    assert o.trial is not None and o.trial.outcome == end.outcome, (o.trial, end)
    assert st.settings.on is False, "фильтр, выключенный в чате, включило подтверждение из терминала"
    assert not st.core.accepted.filter, "после выключения принята таблица с фильтром"


def test_a_sync_without_changes_by_the_bot_does_not_touch_the_terminal_trial(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    trying = st.core.trying
    assert bot.fw.sync() == "ok"
    assert term.fw.trial() == trial and st.core.trying == trying and st.core.until is not None, \
        "сверка бота без расхождения оборвала пробу терминала"
    assert _untold(bot, term) == [[], []]


def test_a_placement_by_the_bot_closes_the_terminal_trial_and_the_terminal_sees_it_closed(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    st.src.awg_ports.append(51821)                       # состав сети сменился — другая принятая таблица
    assert bot.fw.sync() == "applied"
    assert bot.fw.trial() is None and term.fw.trial() is None
    assert term.fw.last().outcome == "cut" and not term.fw.last().told
    with pytest.raises(ApiError) as e:
        term.fw.confirm(trial.id)
    assert _why(e) == m.TRIAL_GONE and e.value.data.get("outcome") == "cut"
    assert (st.settings.list, st.settings.on) == ([A, B], True), "обрыв пробы записал её список"
    # итог берёт один: пока он его доставляет, сосед тот же итог не отдаёт (иначе два сообщения в чате)
    assert _untold(bot, term) == [[trial.id], []], "итог обрыва не отдан или отдан обоим"
    got = term.fw.rollback(trial.id)
    assert got.fresh and got.end.outcome == "cut"
    assert _untold(bot, term) == [[], []], "итог, взятый откатом терминала, бот отдаёт ещё раз"


def test_a_placement_by_the_bot_inside_the_terminal_confirm_closes_it_as_confirmed_once(st, bot, term):
    """Наблюдатель настроек бота увидел запись терминала и поставил таблицу раньше него."""
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)

    def watcher() -> None:
        if st.settings.on and st.settings.list == [A]:
            st.settings.watch = None
            bot.fw.sync()
    st.settings.watch = watcher
    end = term.fw.confirm(trial.id)
    st.settings.watch = None
    assert end.outcome == "confirmed" and bot.fw.last().outcome == "confirmed", "постановка в окне — не «подтверждена»"
    assert st.core.accepted == _spec(term, A) and (st.settings.list, st.settings.on) == ([A], True)
    assert _untold(bot, term) == [[], []], "итог отдан и ответом подтверждения, и тактом"


# ── оборванное подтверждение и повтор другим процессом ──────────────────────

def _crash_after_settings(st: Stand, p: _Proc, trial: int) -> None:
    """Подтверждение процесса `p` оборвано сразу после записи настроек: отметка стоит, таблица не принята."""
    def crash() -> None:
        if st.settings.on and st.settings.list == [A]:
            raise KeyboardInterrupt
    st.settings.watch = crash
    with pytest.raises(KeyboardInterrupt):
        p.fw.confirm(trial)
    st.settings.watch = None


def test_a_confirm_crashed_in_the_terminal_is_finished_by_the_bot(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    _crash_after_settings(st, term, trial.id)
    end = bot.fw.confirm(trial.id)
    assert end.outcome == "confirmed", "повтор подтверждения другим процессом — не «подтверждена»"
    assert st.core.accepted == _spec(bot, A) and st.core.until is None
    assert (st.settings.list, st.settings.on) == ([A], True)
    assert _untold(bot, term) == [[], []]


def test_a_confirm_crashed_in_the_terminal_and_rolled_back_in_the_chat_restores_the_settings(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    _crash_after_settings(st, term, trial.id)
    got = bot.fw.rollback(trial.id)
    assert got.fresh and got.end.outcome == "rolled"
    assert (st.settings.list, st.settings.on) == ([A, B], True), "откат оставил настройки оборванного подтверждения"
    assert st.core.live() == _spec(bot, A, B)


def test_a_confirm_crashed_in_the_terminal_whose_term_ran_out_is_confirmed_by_the_bot_tick(st, bot, term):
    _on(st, term, A, B)
    trial = term.fw.trial_start([A], 60)
    _crash_after_settings(st, term, trial.id)
    st.tick(61)
    ends = bot.fw.tick()
    assert [(e.id, e.outcome) for e in ends] == [(trial.id, "confirmed")], "настройки записаны, а итог не «подтверждена»"
    assert [e.id for e in term.fw.tick()] == [], "итог, который доставляет бот, отдан и терминалу"
    assert bot.fw.told(trial.id) and not term.fw.told(trial.id), "итог отдан двум получателям"
    assert bot.fw.sync() == "applied" and st.core.accepted == _spec(bot, A), "сверка не доставила подтверждённую таблицу"


# ── два старта ──────────────────────────────────────────────────────────────

def test_a_second_start_from_the_other_process_is_refused_and_the_first_table_stays(st, bot, term):
    trial = term.fw.trial_start([A], 60)
    trying = st.core.trying
    with pytest.raises(ApiError) as e:
        bot.fw.trial_start([B], 60)
    assert _why(e) == m.TRIAL_RUNNING
    assert st.core.trying == trying and term.fw.trial() == trial


def test_a_start_while_the_other_one_is_between_its_table_and_its_record_is_refused(st, bot, term):
    st.settings.list = []
    term.fw.sync()
    got: list = []

    def second() -> None:
        with pytest.raises(ApiError) as e:
            bot.fw.trial_start([B], 60)
        got.append(_why(e))
    term.core.after["host_try"] = second
    trial = term.fw.trial_start([A], 60)
    assert got == [m.TRIAL_RUNNING]
    assert st.core.trying == _spec(term, A) and bot.fw.trial() == trial, "вторая постановка подменила пробную таблицу"


def test_two_starts_past_the_host_check_leave_the_table_of_the_recorded_trial(st, bot, term):
    """Обе пробы спросили службу хоста раньше, чем любая поставила таблицу. Запись
    одна — и в ядре должна стоять таблица именно этой пробы: иначе человек
    проверяет вход одной таблицей, а подтверждение примет другую."""
    term.fw.sync()
    lost: list = []

    def other() -> None:
        try:
            bot.fw.trial_start([B], 60)
        except ApiError as e:
            lost.append(e.data.get("why"))
    term.core.after["host_state"] = other
    trial = term.fw.trial_start([A], 60)                 # запись занята до службы хоста: сосед до неё не дошёл
    assert lost == [m.TRIAL_RUNNING], "второй старт не отказан"
    rec = bot.fw.trial()
    assert rec is not None and rec.id == trial.id and rec.allow == [A]
    assert st.core.live() == _spec(term, A), "в ядре пробная таблица отказанного старта, а запись — другой пробы"


# ── итог: такт бота и опрос терминала наперегонки ───────────────────────────

def test_the_tick_and_the_poll_over_an_expired_trial_hand_the_outcome_to_one_receiver(st, bot, term):
    trial = term.fw.trial_start([A], 60)
    st.tick(61)
    term_seen: list = []
    bot.core.after["host_state"] = lambda: term_seen.append([e.id for e in term.fw.tick()])
    ends = bot.fw.tick()                                 # терминал закрыл запись в окне такта бота и взял итог
    assert term_seen == [[trial.id]] and [e.id for e in ends] == [], "итог не взят никем или взят обоими"
    assert bot.fw.last().outcome == "expired"
    claims = [term.fw.told(trial.id), bot.fw.told(trial.id)]
    assert claims == [True, False], "отметку «доставлено» получили оба или никто"
    assert _untold(bot, term) == [[], []]


def test_the_tick_after_the_poll_has_told_gives_nothing(st, bot, term):
    trial = term.fw.trial_start([A], 60)
    st.tick(61)
    assert [e.id for e in term.fw.tick()] == [trial.id] and term.fw.told(trial.id)
    assert bot.fw.tick() == [], "итог, сообщённый терминалом, бот отдал ещё раз"


def test_a_silent_host_service_in_the_bot_tick_does_not_close_the_terminal_trial(st, bot, term):
    from awgbot.agent.firewall.ops import Refused
    trial = term.fw.trial_start([A], 60)
    st.core.refuse["host_state"] = Refused("unavailable", "", "", "host_state")
    assert bot.fw.tick() == []
    assert term.fw.trial() == trial, "не узнать — не «кончилась»: запись закрыта по отказу"


# ── неотданные итоги нескольких проб ────────────────────────────────────────

def _three_untold(st: Stand, bot: _Proc, term: _Proc) -> list[int]:
    """Три кончившиеся пробы, итог ни одной не отдан: срок, обрыв постановкой, срок."""
    t1 = term.fw.trial_start([A], 60)
    st.tick(61)
    t2 = bot.fw.trial_start([A, B], 60)                  # закрывает первую: её итог никому
    st.src.awg_ports.append(51821)
    term.fw.sync()                                       # обрывает вторую: итог никому
    t3 = term.fw.trial_start([C], 60)
    st.tick(61)
    assert [e.id for e in bot.fw.tick()] == [t1.id, t2.id, t3.id]
    return [t1.id, t2.id, t3.id]


def test_untold_outcomes_of_several_trials_go_each_to_exactly_one_receiver(st, bot, term):
    ids = _three_untold(st, bot, term)
    seen_bot, seen_term = [e.id for e in bot.fw.tick()], [e.id for e in term.fw.tick()]
    assert seen_bot == ids and seen_term == [], "итоги, которые доставляет бот, отданы и терминалу (или не все — боту)"
    assert bot.fw.told(ids[0]) and not term.fw.told(ids[0]), "доставленный итог отмечен дважды"
    assert [e.id for e in bot.fw.tick()] == ids[1:], "свою недоставленную часть бот повторить не может"
    st.tick(31)                                          # бот так и не доставил: срок его аренды вышел
    assert [e.id for e in term.fw.tick()] == ids[1:], "недоставленные итоги после срока аренды не отдаются соседу"
    for i in ids[1:]:
        assert term.fw.told(i) and not bot.fw.told(i)
    assert _untold(bot, term) == [[], []]


def test_an_untold_outcome_taken_by_a_rollback_in_one_process_is_not_given_by_the_other(st, bot, term):
    ids = _three_untold(st, bot, term)
    got = term.fw.rollback(ids[0])
    assert got.fresh and got.end.outcome == "expired"
    assert not bot.fw.told(ids[0]), "итог, взятый откатом терминала, бот отметил ещё раз"
    assert [e.id for e in bot.fw.tick()] == ids[1:]
    with pytest.raises(ApiError) as e:                   # итог отдан — о давней пробе модуль больше не помнит
        term.fw.rollback(ids[0])
    assert _why(e) == m.TRIAL_GONE

