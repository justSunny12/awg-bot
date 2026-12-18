"""Откат удержания, сданный в сессию и не дошедший (сессия оборвалась после сдачи), приветствие повторяет тем же
номером — и в идущем откате набора, и после него; срок ответа — от повтора, один раз на слово; откат удержания
другого хода не повторяется.

Цена ошибки: шлюз, у которого связь моргнула сразу после команды отката, полчаса стоит на новой версии, затем «откат
не удался» и ручное «🔁 Повторить» (пропавший дольше 15 минут откат получал, вернувшийся раньше — нет), а после
отката набора его запись ещё и держит очередь и новый ход до того же срока; мерцающая сессия бесконечно отодвигает
«не вернулся»; шлюз возвращается к версии до давнего хода.
"""
from __future__ import annotations

from datetime import timedelta

from awgbot.agent.updates.store import RUN, Store
from tests5.kit import T0

from ._make import NEWER, VERSION, Gw, bare, moment, rider, upd_ack
from .test_fleet_back import FAIL, _done, _fleet, _step
from .test_fleet_mid_command import _rolled

JOB = "updates.fleet"


def _reverts(words) -> list[dict]:
    return [dict(b) for k, b in words if k == "upd_revert"]


def test_a_hello_in_a_rollback_resends_the_handed_in_revert_and_the_answer_ends_it(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    _done(u, 1, _step(u, 1))
    upd_ack(u.st, 2, _step(u, 2), "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    (_s, body), = u.p.fleet.words("upd_revert")
    again = _reverts(rider(u.st).opened(1, NEWER))      # слово сдано, но не дошло: шлюз вернулся той же версией
    assert again == [dict(body)], "приветствие в откате не повторило откат удержания тем же номером"
    assert bare(again[0]["to"]) == VERSION
    upd_ack(u.st, 1, body, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    u.st.tick(JOB)
    assert u.api.run().state == "rolled_back", f"откат после повтора не кончился — {u.api.run().state!r}"


def test_a_hello_after_the_rollback_resends_the_handed_in_revert(make):
    u = _rolled(make)
    again = _reverts(rider(u.st).opened(1, NEWER))
    assert again == [{"id": "c1", "to": "v" + VERSION}], "приветствие после отката не повторило откат удержания"
    upd_ack(u.st, 1, {"id": "c1"}, "reverted", version=VERSION)
    assert Store(u.st.kernel).gw(1)["state"] == "reverted"


def test_a_flickering_session_moves_the_term_of_a_resent_revert_once(make):
    """Первый повтор даёт полный срок от себя, следующие приветствия срок не отодвигают: «откат не удался» — через
    срок от первого повтора."""
    u = _rolled(make)
    store = Store(u.st.kernel)
    store.gw_put(1, {**store.gw(1), "at": moment(T0 - timedelta(minutes=20))})
    rider(u.st).opened(1, NEWER)
    first = store.gw(1)["at"]
    assert first == moment(), "повтор не дал срока от себя"
    u.st.clock.shift(minutes=20)
    assert _reverts(rider(u.st).opened(1, NEWER)), "второе приветствие не повторило слово"
    assert store.gw(1)["at"] == first, "срок отодвинут вторым приветствием"
    u.st.clock.shift(minutes=11)
    u.st.tick(JOB)
    assert store.gw(1)["state"] == "revert_failed", "через срок от первого повтора откат не признан неудачным"


def test_a_hello_does_not_resend_a_revert_of_another_run(make):
    u = _rolled(make)
    store = Store(u.st.kernel)
    store.put_dict(RUN, {**store.get_dict(RUN), "id": "r2"})
    before = store.gw(1)
    assert _reverts(rider(u.st).opened(1, NEWER)) == [], "откат удержания другого хода повторён"
    assert store.gw(1) == before


def test_a_fresh_hand_in_after_the_rollback_gets_its_own_resent_term(make):
    """Откат удержания, уже повторённый приветствием в идущем откате (`resent`), сдан после отката заново и снова не
    дошёл: повтор приветствием даёт срок от себя — «откат не удался» не раньше срока от этого повтора."""
    u = _rolled(make)
    store = Store(u.st.kernel)
    store.gw_put(1, {**store.gw(1), "state": "done", "resent": "c1", "at": moment(T0 - timedelta(hours=1))})
    u.st.tick(JOB)                                       # пропавший посреди отката вернулся — откат сдан заново
    assert store.gw(1)["state"] == "reverting" and not store.gw(1).get("pending")
    u.st.clock.shift(minutes=25)
    assert _reverts(rider(u.st).opened(1, NEWER)), "приветствие не повторило откат"
    assert store.gw(1)["at"] == moment(u.st.clock.now()), "повтор новой сдачи не дал срока от себя"
    u.st.clock.shift(minutes=6)
    u.st.tick(JOB)
    assert store.gw(1)["state"] == "reverting", "откат признан неудачным по сроку прежней сдачи"
