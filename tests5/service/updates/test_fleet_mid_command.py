"""Одно определение «шлюз посреди своей команды» у всех читателей: шаг в пути или возврат, уже сданный в сессию, —
вслед за сервером или из удержания после отката хода. Сданный возврат из удержания держит очередь вне хода и довоз I1.
Порт `Releases.in_flight` — то же определение со сроком: запись, отпущенная без сессии (`freed`), не держит.

Цена ошибки: второй шлюз получает команду, пока первый ставится; смена ключей линка ради I1 перезапускает агент
посреди возврата шлюза или бессрочно ждёт шлюз, пропавший посреди команды.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates.store import RUN, Store
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, moment, releases_port, upd_ack

JOB = "updates.fleet"
LONG_AGO = T0 - timedelta(hours=1)


def _rolled(make, *gws: Gw):
    """Ход r1 до NEWER откачен; шлюзу 1 (на NEWER, давно на связи, если не сказано иное) только что сдан откат
    удержания — запись `reverting`, `why=fleet`, без несданного слова."""
    u = make(Gw(1, version=NEWER, since=LONG_AGO), *gws)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rolled_back",
                         "steps": [["gw", 1, "v" + NEWER]], "undo": 0, "revert_failed": [], "failed_on": 1,
                         "reason": ""})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "reverting", "hold": True, "pending": "", "at": moment()})
    return u


def test_outside_a_run_a_handed_in_revert_from_the_hold_holds_the_queue(make):
    """Вне хода другой шлюз новее сервера команды не получает, пока первый возвращается из удержания; ответ —
    получает."""
    u = _rolled(make, Gw(2, version=NEWER))
    u.st.tick(JOB)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_revert") == [], "второй шлюз получил команду, пока первый возвращается"
    upd_ack(u.st, 1, {"id": "c1"}, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [2], "после ответа первого очередь не пошла"


@pytest.mark.parametrize("record, held", [
    ({"why": "back", "state": "reverting", "pending": ""}, True),
    ({"why": "fleet", "run": "r1", "hold": True, "state": "reverting", "pending": ""}, True),
    ({"why": "back", "state": "reverting", "pending": "upd_revert"}, False),
    ({"why": "fleet", "run": "r1", "hold": True, "state": "reverting", "pending": "upd_revert"}, False),
    ({"why": "fleet", "run": "r1", "state": "sent", "off_since": moment(T0 - timedelta(minutes=20)), "freed": True}, False),
    ({"why": "back", "state": "reverting", "pending": "", "off_since": moment(T0 - timedelta(minutes=20)),
      "freed": True}, False),
], ids=["back", "from-hold", "back-not-handed-in", "from-hold-not-handed-in", "step-freed", "revert-freed"])
def test_the_releases_port_tells_a_gateway_mid_command_by_the_same_rule(make, record, held):
    """Порт довоза I1: сданный возврат любого вида — шлюз посреди своей команды; несданный — нет; запись,
    отпущенная по сроку без сессии (`freed`), — нет."""
    u = make(Gw(1))
    port = releases_port(u.st)
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "target": "v" + VERSION, "prev": "v" + NEWER,
                                  "at": moment(), **record})
    assert (port.running(), port.in_flight()) == (False, held)
