"""Эпизод «без кворума», кончившийся тем, что право записи вернул журнал мимо правила лидера (рычаг,
возврат эпохи), — закрывается так же, как принятием эпохи и пересозданием машины после возврата
(quorum/leader `_quorum_machine_sync` → quorum/fence `_quorum_fence_episode_close`).

Машина лидера подстраивается под журнал и снимает своё ограждение; отметка эпизода в записи
(`rsv_qlog.fenced`) — тоже: следующее лишение кворума — новый эпизод со своим уведомлением и своим
моментом, а не продолжение давнего «уже сказано».

Цена ошибки: лишённый кворума сервер (бот не обрабатывает запросы пользователей) молчит
администратору; карточка называет начало давно кончившегося эпизода.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events as ev

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_quorum_fence import _Q, _fence, _lead

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

OLD_SINCE = "2026-01-02T03:04:00+03:00"


@pytest.fixture()
def q(mv, monkeypatch):
    return _Q(mv.svc, monkeypatch)


def _fenced_and_lever(q) -> None:
    """Лишён кворума (сказано), начало эпизода — давно; право записи вернул журнал мимо правила."""
    _lead(q)
    _fence(q)
    mark = q.fenced_mark()
    assert mark.get("on") and mark.get("told"), f"подготовка: лишение кворума не сказано: {mark}"
    q.s.rsv_update("rsv_qlog", fenced={**mark, "since": OLD_SINCE})
    q.s.__dict__["_quo_fenced_since"] = OLD_SINCE
    eventkit.take(q.s)
    assert q.s.db.jrn_unfence(why="DUMMY: право записи вернул рычаг") is not None
    assert q.meta()[:2] == ("self", "holder")


def test_the_machine_following_the_journal_closes_the_episode(q):
    _fenced_and_lever(q)
    q.tick()
    assert not q.s._qleader.fenced, "подготовка: машина не подстроилась под журнал"
    mark = q.fenced_mark()
    assert mark.get("on") is False and mark.get("until"), f"эпизод «без кворума» пережил возврат записи: {mark}"
    assert mark.get("told") is True, "отметка «сказано» снята — «кворум вернулся» правило лидера не скажет"
    assert not q.s.reserve_quorum_count().get("fenced_since"), q.s.reserve_quorum_count()


def test_the_next_fencing_after_the_lever_is_told_with_its_own_moment(q):
    _fenced_and_lever(q)
    q.tick()
    acts = _fence(q)
    assert q.meta()[:2] == ("self", "follower"), "подготовка: второе лишение не легло"
    told = [e for e in eventkit.take(q.s) if e.kind == ev.evt_reserveQuorum_fenced]
    assert not eventkit.of(eventkit._notes(acts), ev.evt_reserveQuorum_fenced)
    assert len(told) == 1, f"второе лишение кворума не сказано; отметка: {q.fenced_mark()}"
    since = q.s.reserve_quorum_count().get("fenced_since")
    assert since and since != OLD_SINCE, f"карточка: без кворума с {since} — начало прошлого эпизода"
    assert q.fenced_mark().get("since") != OLD_SINCE
