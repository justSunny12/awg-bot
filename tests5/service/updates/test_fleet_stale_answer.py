"""Ответ шлюза вперёд — устаревший и повторный. Ответ вперёд (`accepted`, `done`, неудача) на команду, откат которой
уже сдан (`reverting`) или рассужен, записи не трогает: решение об откате итог шага отменяет, свой ответ у отката
будет. Повтор того же итога вперёд (`done`, неудача) — без записи и слов: шлюз отвечает на повтор слова тем же
номером, пока прежний ответ лежит в его очереди. Несданный откат удержания последнего хода у шлюза, уже стоящего на
прежней версии, снимается без слова.

Цена ошибки: `done`, обогнавший откат удержания, возвращает запись к шагу — откат сдаётся заново, а если вторая сдача
не ушла и ответ отката потерялся, запись висит до следующего хода, и такт читает службу хоста каждые 30 секунд;
возврат вслед за сервером, затёртый ответом прежней команды, теряет своё слово; повтор ответа даёт второе «догнал»
или «не обновился», лишний счёт повторов и шаг хода дважды.
"""
from __future__ import annotations

from datetime import timedelta

from awgbot.agent.updates.store import RUN, Store
from awgbot.proto import events as ev
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, moment, upd_ack
from .test_fleet_back import _done, _step, _variants

JOB = "updates.fleet"
FAIL = {"c": "install", "d": "DUMMY installer said no"}
LONG_AGO = T0 - timedelta(hours=1)


def _fleet(make, *gws: Gw):
    u = make(*gws)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    u.api.check()
    return u, Store(u.st.kernel)


def _rolled_back(store: Store, run_id: str = "r1") -> None:
    """Последний ход `run_id` до NEWER откачен."""
    store.put_dict(RUN, {"id": run_id, "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rolled_back",
                         "steps": [["gw", 1, "v" + NEWER]], "undo": 0, "revert_failed": [], "failed_on": 1,
                         "reason": ""})


def _hold(store: Store, state: str, *, pending: str = "") -> None:
    """Запись шлюза 1: шаг c1 хода r1 до NEWER с удержанием, состояние `state`."""
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": state, "hold": True, "pending": pending, "at": moment()})


def _reads(u) -> int:
    return len(u.p.host.calls_of("update.state"))


# ── ответ вперёд после сданного отката ───────────────────────────────────────

def test_a_done_racing_the_handed_in_revert_of_the_hold_leaves_it_reverting(make):
    """Откат удержания сдан шлюзу, вышедшему на связь выпуском хода с записью `accepted`; его `done` того же номера
    приходит следом — запись остаётся `reverting`, второго отката такт не сдаёт; `reverted` — удержание снято, слов
    нет."""
    u, store = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO))
    _rolled_back(store)
    _hold(store, "accepted")
    told = u.st.events.kinds()
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_revert") == [(1, {"id": "c1", "to": "v" + VERSION})]
    assert store.gw(1)["state"] == "reverting" and store.gw(1)["pending"] == ""
    upd_ack(u.st, 1, {"id": "c1"}, "done", version=NEWER)
    assert store.gw(1)["state"] == "reverting", "ответ вперёд затёр сданный откат"
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd_revert")) == 1, "откат удержания сдан второй раз"
    upd_ack(u.st, 1, {"id": "c1"}, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    assert store.gw(1)["state"] == "reverted" and store.gw(1)["hold"] is False
    assert u.st.events.kinds() == told, "тихий откат удержания дал слово"


def test_a_done_of_the_held_command_leaves_the_return_after_the_server(make):
    """Возврат вслед за сервером ушёл номером записи с удержанием (ход сменился другим); `done` прежней команды того
    же номера — запись остаётся возвратом с тем же номером; `reverted` — одно «последовал вниз»."""
    u, store = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO))
    _rolled_back(store, run_id="r2")
    _hold(store, "done")
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_revert") == [(1, {"id": "c1", "to": "v" + VERSION})]
    upd_ack(u.st, 1, {"id": "c1"}, "done", version=NEWER)
    st = store.gw(1)
    assert (st["id"], st["state"], st["why"]) == ("c1", "reverting", "back"), "ответ вперёд затёр возврат"
    upd_ack(u.st, 1, {"id": "c1"}, "reverted", version=VERSION)
    assert _variants(u, ev.evt_gateway_followed) == ["down"]


# ── повтор того же итога ─────────────────────────────────────────────────────

def _catchup(make):
    """Шлюз 1 на OLDER догоняет до выпуска набора командой c1 вне хода."""
    u, store = _fleet(make, Gw(1, version=OLDER, since=LONG_AGO))
    store.gw_put(1, {"id": "c1", "run": "", "why": "catchup", "target": "v" + VERSION, "prev": "v" + OLDER,
                     "state": "accepted", "hold": False, "pending": "", "at": moment(), "tries": 0})
    return u, store


def test_a_repeated_done_outside_a_run_is_told_once(make):
    u, _store = _catchup(make)
    for _ in range(2):
        upd_ack(u.st, 1, {"id": "c1"}, "done", version=VERSION)
    assert len(u.st.events.of(ev.evt_gateway_caught_up)) == 1, "повтор ответа — второе «догнал»"


def test_a_repeated_done_in_a_run_is_one_step(make):
    u, store = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    cmd = _step(u, 1)
    _done(u, 1, cmd)
    _done(u, 1, cmd)
    steps = [s for s in store.get_dict(RUN)["steps"] if s[0] == "gw"]
    assert steps == [["gw", 1, "v" + NEWER]], f"повтор ответа — шаг хода дважды: {steps}"


def test_a_repeated_failure_outside_a_run_is_told_once_and_counted_once(make):
    u, store = _catchup(make)
    for _ in range(2):
        upd_ack(u.st, 1, {"id": "c1"}, "failed", version=OLDER, why=FAIL)
    assert len(u.st.events.of(ev.evt_gateway_catchup_failed)) == 1, "повтор неудачи — второе слово"
    assert store.gw(1)["tries"] == 1, "повтор неудачи — лишний счёт повторов"


def test_a_repeated_accepted_of_the_same_stage_keeps_the_term_and_wakes_nothing(make):
    """Ответ `accepted` той же ступени (шлюз отвечает на переспрос, пока ставится) срок ответа не двигает, слова хода
    не даёт и такт не будит; другая ступень — продвижение: срок от неё."""
    u, store = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    cmd = _step(u, 1)
    upd_ack(u.st, 1, cmd, "accepted", version=VERSION, step="fetch")
    u.st.clock.shift(minutes=20)
    at, told = store.gw(1)["at"], u.st.events.kinds()
    wakes = u.st.sched.requests.count(("wake", JOB, 0, 0))
    upd_ack(u.st, 1, cmd, "accepted", version=VERSION, step="fetch")
    assert store.gw(1)["at"] == at, "повтор `accepted` продлил срок ответа"
    assert u.st.events.kinds() == told, "повтор `accepted` дал слово хода"
    assert u.st.sched.requests.count(("wake", JOB, 0, 0)) == wakes, "повтор `accepted` разбудил такт"
    upd_ack(u.st, 1, cmd, "accepted", version=VERSION, step="apply")
    st = store.gw(1)
    assert st["step"] == "apply" and st["at"] != at, "новая ступень не записана"


# ── несданный откат, а шлюз уже на прежней ───────────────────────────────────

def _undelivered(make):
    """Ход r1 откачен; откат удержания шлюзу 1 не сдан (`pending`), а шлюз уже на прежней версии."""
    u, store = _fleet(make, Gw(1, version=VERSION, since=LONG_AGO))
    _rolled_back(store)
    _hold(store, "reverting", pending="upd_revert")
    return u, store


def _cleared_quietly(u, store: Store) -> None:
    told = u.st.events.kinds()
    u.st.tick(JOB)
    assert u.p.fleet.said == [], "шлюзу на прежней версии ушло слово"
    st = store.gw(1)
    assert (st["state"], st["hold"], st["pending"]) == ("", False, ""), f"запись осталась висеть: {st}"
    assert u.st.events.kinds() == told
    reads = _reads(u)
    for _ in range(3):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    assert _reads(u) == reads, "такт читает службу хоста ради снятой записи"


def test_an_undelivered_revert_of_a_gateway_already_back_is_dropped_quietly(make):
    u, store = _undelivered(make)
    _cleared_quietly(u, store)


def test_a_forward_failure_on_an_undelivered_revert_leaves_the_record(make):
    """Неудача вперёд на записи с несданным откатом записи не трогает; такт снимает откат, как без неё."""
    u, store = _undelivered(make)
    before = store.gw(1)
    upd_ack(u.st, 1, {"id": "c1"}, "failed", version=VERSION, why=FAIL)
    assert store.gw(1) == before, "ответ вперёд переписал запись отката"
    _cleared_quietly(u, store)
