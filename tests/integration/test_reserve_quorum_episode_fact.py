"""Эпизоды кворума, кончившиеся переездом или забранной эпохой: закрываются фактом, а не шагом.

- сказанная ничья кончается отбоем «переехали» только по факту переезда: у лидера — его
  пользователи у резерва (отъезд), у кандидата — приём состоялся (обслуживание); на шагах, с
  которых переезд ещё срывается (передача у лидера, приём у кандидата), — ни отбоя, а сорвался —
  ничья тем же эпизодом: ни отбоя, ни второй тревоги; счёт отбоя кандидата — по его машине до
  снятия;
- отметка «без кворума» не переживает эпизод, кончившийся принятием эпохи второй стороны и
  возвратом: следующее лишение кворума сказано, старт без большинства после него сказан, карточка
  не называет начало прошлого эпизода;
- ничья о госте (лидер линии основы на резерве): взглядов шлюзов у гостя нет, ничьей он не видит
  и тревоги не шлёт — отбоя при возврате ждать нечего.

Уведомления — по именам событий и вариантам (tests/eventkit), не по фразам.

Цена ошибки: громкий отбой «пользователи переехали», когда переезд сорвался, и следом вторая
громкая тревога о той же ничьей; лишённый кворума сервер (бот не обрабатывает запросы
пользователей) молчит администратору, а «кворум вернулся» приходит без «кворума нет»; карточка
называет момент давно кончившегося эпизода.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.proto import events as ev

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_vote_common import box
from tests.integration.test_reserve_quorum_fence import _Q, _notes as _fence_notes
from tests.integration.test_reserve_quorum_tie import T_TIE, W, _Cand, _Lead, _Q3, _addr, _adopt_at_home, _tie_notes

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["box"]


def _over(s, took: list | None = None) -> list:
    """Отбои ничьей, выпущенные с прошлого взгляда (очередь забирается вся)."""
    return [e for e in (eventkit.take(s) if took is None else took) if e.kind == ev.evt_reserveQuorum_tie_over]


def _fenced_told(s) -> list:
    """«Без кворума», выпущенное в очередь событий с прошлого вызова (забирается)."""
    return [e for e in eventkit.take(s) if e.kind == ev.evt_reserveQuorum_fenced]


# ── ничья лидера: отбой — по отъезду, не по шагу передачи ──────────────────

@pytest.fixture()
def ld(mv, monkeypatch):
    w = _Lead(mv.svc, monkeypatch)
    w.start()
    return w


@pytest.mark.parametrize("step", ["pkg", "record", "release", "released"])
def test_a_leader_tie_is_not_over_on_a_handover_step_and_goes_on_after_the_move_fails(ld, step):
    ld.tie()
    ld.run(T_TIE + 5)
    assert _tie_notes(ld.s), "подготовка: тревога ничьей лидера не пришла"
    ld.s.reserve_set_out("leaving", step=step)            # переезд идёт (с записи шлюзам уже «away») и ещё срывается
    ld.run(30)
    over = _over(ld.s)
    assert not over, f"шаг {step}: отбой «переехали» до переезда: {over}"
    assert ld.s.reserve_quorum_tie_view("lead"), "карточка потеряла идущую ничью на шаге передачи"
    ld.s.reserve_set_out("home", step="")                 # срыв переезда: дома, ничья длится
    ld.run(T_TIE + 30)
    took = eventkit.take(ld.s)
    assert not _over(ld.s, took), f"после срыва — отбой ничьей, которая длится: {took}"
    assert not _tie_notes(ld.s, took=took), f"после срыва — вторая тревога того же эпизода: {took}"


def test_a_leader_tie_is_over_as_moved_once_when_the_users_are_at_the_reserve(ld):
    ld.tie()
    ld.run(T_TIE + 5)
    assert _tie_notes(ld.s), "подготовка: тревога ничьей лидера не пришла"
    ld.s.reserve_set_out("leaving", step="release")
    ld.run(15)
    assert not _over(ld.s), "отбой на шаге передачи"
    rm.go_away(ld.s)
    ld.run(30)
    over = _over(ld.s)
    assert [(_addr(n.role), n.variant, n.fields.get("mine")) for n in over] == [(config.ADMIN_ID, "moved", True)], \
        f"отбой по отъезду: {over}"
    assert ld.s.reserve_quorum_tie_view("lead") == {}, "карточка в отъезде показывает кончившуюся ничью"
    ld.run(60)
    assert not _over(ld.s), "отбой повторился в отъезде"


# ── ничья кандидата: отбой — по состоявшемуся приёму ───────────────────────

def test_a_candidate_tie_is_not_over_while_taking_and_goes_on_after_the_opening_fails(box, monkeypatch):
    c = _Cand(box, monkeypatch)
    c.tie()
    c.run(T_TIE + 5)
    assert _tie_notes(c.s), "подготовка: тревога ничьей не пришла"
    c.s.reserve_set_in("taking", kind="code")             # код принят к проверке, открытие запущено
    c.tick()
    c.run(10)
    over = _over(c.s)
    assert not over, f"приём ещё не состоялся, а отбой «переехали» ушёл: {over}"
    assert c.s.reserve_quorum_tie_view("cand"), "карточка потеряла идущую ничью при приёме"
    c.s.reserve_set_in("idle", fail_at="")               # код не подошёл / открытие сорвалось
    c.tie()
    c.run(T_TIE + 30)
    took = eventkit.take(c.s)
    assert not _over(c.s, took), f"после срыва — отбой ничьей, которая длится: {took}"
    assert not _tie_notes(c.s, took=took), f"после срыва — вторая тревога того же эпизода: {took}"
    cand = c.s.__dict__.get("_rsv_qcand")
    assert cand is not None and cand.tie_told, "кандидат после срыва приёма забыл, что ничья сказана"


def test_a_candidate_tie_is_over_as_moved_once_when_serving_with_the_count_before_taking(box, monkeypatch):
    c = _Cand(box, monkeypatch)
    c.tie()
    c.run(T_TIE + 5)
    told = _tie_notes(c.s)
    assert told, "подготовка: тревога ничьей не пришла"
    c.s.reserve_set_in("taking", kind="code")
    c.tick()
    c.run(10)
    assert not _over(c.s), "отбой при приёме"
    assert c.s.__dict__.get("_rsv_qcand") is None, "подготовка: машина кандидата при приёме не снята"
    c.s.reserve_set_in("serving")
    c.tick()
    over = _over(c.s)
    assert sorted(_addr(n.role) for n in over) == sorted(told), f"отбой не тем адресатам: {over}"
    assert {n.variant for n in over} == {"moved"} and all(n.urgency == "critical" for n in over), over
    assert c.s.reserve_quorum_tie_view("cand") == {}, "карточка при обслуживании показывает кончившуюся ничью"
    c.tick()
    c.run(60)
    assert not _over(c.s), "отбой повторился, пока пользователи здесь"
    assert "_quo_ctie" not in c.s.__dict__, "счёт ничьей пережил её отбой"


def test_the_count_of_a_candidate_tie_goes_with_the_pair(box, monkeypatch):
    c = _Cand(box, monkeypatch)
    c.tie()
    c.run(T_TIE + 5)
    c.s.reserve_set_in("taking", kind="code")
    c.tick()
    assert "_quo_ctie" in c.s.__dict__, "подготовка: счёт ничьей до приёма не запомнен"
    c.s.reserve_set_in("idle", fail_at="")
    c.s.reserve_unpair("user")
    assert "_quo_ctie" not in c.s.__dict__, "счёт ничьей пережил снятие пары"


# ── отметка «без кворума» после эпизода с забранной эпохой ─────────────────

FIRST_SINCE = "2026-01-02T03:04:00+03:00"

def _adopted_and_back(q3, monkeypatch) -> tuple[dict, str]:
    """Лишён кворума (сказано) → эпоха принята по пробе → отъезд по принятой эпохе → возврат
    журналом. (Отметка эпизода после возврата, начало первого ограждения.)"""
    _adopt_at_home(q3)
    first = dict(q3.s.rsv_get("rsv_qlog").get("fenced") or {})
    assert first.get("since") and first.get("told"), f"подготовка: первое ограждение не сказано: {first}"
    # первое ограждение — давно (стенные часы теста стоят: моменты эпизодов иначе совпали бы)
    q3.s.rsv_update("rsv_qlog", fenced={**first, "since": FIRST_SINCE})
    q3.s.__dict__["_quo_fenced_since"] = FIRST_SINCE
    with monkeypatch.context() as m:
        m.setattr(q3.s, "reserve_peer_seen", lambda: "down")
        q3.s.reserve_out_tick()
        assert q3.s.reserve_out() == "away", "подготовка: основа не ушла в отъезд по принятой эпохе"
        q3.run(30)
        q3.s.reserve_set_out("home", step="")             # возврат: эпоху отдал гость
    if q3.meta()[:2] != ("self", "holder"):
        q3.s.db.jrn_pass(holder="self", role="holder", why="тест: возврат")
    assert q3.meta()[:2] == ("self", "holder"), f"подготовка: право записи не дома: {q3.meta()}"
    q3.yes = ["b", "a1"]
    q3.run(W + 30)                                        # дома с большинством
    assert q3.meta()[:2] == ("self", "holder"), f"подготовка: дома без права записи: {q3.meta()}"
    return dict(q3.s.rsv_get("rsv_qlog").get("fenced") or {}), FIRST_SINCE


def test_the_next_fencing_after_an_adopted_episode_and_the_return_is_told(mv, monkeypatch):
    q3 = _Q3(mv.svc, monkeypatch)
    q3.start()
    left, old = _adopted_and_back(q3, monkeypatch)
    assert not left.get("on"), f"эпизод прошлого ограждения не закрыт после возврата: {left}"
    eventkit.take(q3.s)
    q3.yes = []
    acts = q3.run(W + 60)                                 # снова без большинства
    assert q3.meta()[:2] == ("self", "follower"), f"подготовка: второе ограждение не легло: {q3.meta()}"
    assert not eventkit.of(eventkit._notes(acts), ev.evt_reserveQuorum_fenced)
    told = _fenced_told(q3.s)
    assert len(told) == 1, f"второе лишение кворума не сказано; отметка после возврата: {left}"
    since = q3.s.reserve_quorum_count().get("fenced_since")
    assert since and since != old, f"карточка: без кворума с {since} — начало прошлого эпизода"


def test_a_restart_without_majority_after_an_adopted_episode_tells_and_shows_its_own_moment(mv, monkeypatch):
    q3 = _Q3(mv.svc, monkeypatch)
    q3.start()
    left, old = _adopted_and_back(q3, monkeypatch)
    for k in ("_rsv_qleader", "_quo_fenced", "_quo_fenced_since", "_quo_start_pending", "_quo_ld_at"):
        q3.s.__dict__.pop(k, None)                        # перезапуск процесса
    eventkit.take(q3.s)
    q3.yes = []
    q3.s.reserve_quorum_leader_start()
    acts = q3.run(900)
    assert not eventkit.of(eventkit._notes(acts), ev.evt_reserveQuorum_fenced)
    told = _fenced_told(q3.s)
    since = q3.s.reserve_quorum_count().get("fenced_since")
    assert len(told) == 1, f"старт без большинства не сказан; карточка: без кворума с {since}; отметка: {left}"
    assert since and since != old, f"карточка: без кворума с {since} — начало прошлого эпизода"


def test_an_epoch_adopted_later_without_a_fence_act_shows_no_old_moment(mv, monkeypatch):
    """После возврата эпоха снова принята мимо действия `fence` (слово `qstate`): машина
    ограждена, а карточка не называет начало закрытого эпизода."""
    q3 = _Q3(mv.svc, monkeypatch)
    q3.start()
    _left, old = _adopted_and_back(q3, monkeypatch)
    e = q3.s.reserve_quorum_epoch()
    q3.s.reserve_quorum_pair_in("qstate", {"l": "a", "e": e + 1, "holder": "peer", "r": "lead"})
    assert q3.meta()[:2] == ("peer", "follower"), f"подготовка: эпоха по qstate не принята: {q3.meta()}"
    q3.run(10)
    since = q3.s.reserve_quorum_count().get("fenced_since") or ""
    assert since != old, f"карточка ограждения по принятой эпохе называет прошлый эпизод: {since}"


@pytest.fixture()
def q(mv, monkeypatch):
    return _Q(mv.svc, monkeypatch)


def test_an_adoption_keeps_the_moment_of_its_own_fencing_on_the_card(q):
    """Лишён кворума → эпоха принята по пробе: эпизод закрыт, а карточка, пока эпоху держит
    вторая сторона, по-прежнему называет начало этого ограждения."""
    from tests.integration.test_reserve_quorum_fence import _fence, _lead
    _lead(q)
    _fence(q)
    since = dict(q.s.rsv_get("rsv_qlog").get("fenced") or {}).get("since")
    assert since, "подготовка: отметка ограждения без момента"
    e = q.s.reserve_quorum_epoch()
    q.probe("a1", e=e + 1)
    assert q.meta()[:2] == ("peer", "follower"), f"подготовка: эпоха по пробе не принята: {q.meta()}"
    rec = dict(q.s.rsv_get("rsv_qlog").get("fenced") or {})
    assert rec.get("on") is False and rec.get("told") is True, f"эпизод не закрыт принятием эпохи: {rec}"
    q.tick()
    assert q.s.reserve_quorum_count().get("fenced_since") == since, q.s.reserve_quorum_count()


# ── ничья о госте ───────────────────────────────────────────────────────────

GUEST_MEMBERS = ["a", "b", "a1", "a2", "a3"]              # у гостя голосующие a, a1, a2, a3 — v = 4


def test_the_guest_sees_no_tie_about_itself_and_raises_no_alarm(services, monkeypatch):
    """Гость — лидер линии основы на резерве. «Нет» в ничьей лидера — только по копиям `qview`, а
    шлюзы основы шлют их резерву и основе, не гостю: половина «да» и половина «не вижу» у гостя —
    не ничья, тревоги нет (и отбоя при возврате ждать нечего)."""
    monkeypatch.setattr(config, "GUEST", True)
    q = _Q(services, monkeypatch)
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": list(GUEST_MEMBERS), "port": 8789})
    acts: list[tuple] = []
    for _ in range(int((T_TIE + 60) // 5)):
        q.probe("a1")
        q.probe("a2")
        q.probe("a", w="uns")
        q.probe("a3", w="uns")
        acts += q.tick()
        q.advance(5)
    ld = services.__dict__.get("_rsv_qleader")
    assert ld is not None and ld.v == 4, f"подготовка: у гостя не четыре голосующих: {getattr(ld, 'v', None)}"
    alarms = [n for n in _fence_notes(acts, q) if getattr(n, "kind", "") == ev.evt_reserveQuorum_tie]
    assert not alarms, f"гость поднял тревогу ничьей о себе: {alarms}"
    assert not dict(services.rsv_get("rsv_qlog").get("tie_lead") or {}).get("told")
