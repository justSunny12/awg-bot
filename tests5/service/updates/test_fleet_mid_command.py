"""Одно определение «шлюз посреди своей команды» у всех читателей: шаг в пути или возврат, уже сданный в сессию, —
вслед за сервером или из удержания после отката хода. Сданный возврат из удержания держит очередь вне хода, ход
(«🔁 Повторить») и довоз I1 — на связи до ответа, без сессии не дольше `LOST_AFTER_S` от обрыва; причина стоянки хода
называет версию, на которую шлюз возвращается. Команда вне хода, которую шлюз мог не получить (`sent`), повторяется
приветствием тем же номером и в идущем ходе — ход ждёт её итога; шаг прошлого хода приветствие шлюза,
пропавшего посреди него, сбрасывает — ход даёт свою команду. Порт `Releases.in_flight` — то же определение со сроком.

Цена ошибки: «Повторить» после отката даёт команду шлюзу, который ещё возвращается, или ступень сервера поверх его
установки — шлюз отвечает «занят», и весь ход откатывается; второй шлюз получает команду, пока первый ставится; шлюз,
у которого связь моргнула сразу после команды, получает команду хода новым номером, отвечает «занят» — откат всего
парка вместе с сервером; смена ключей линка ради I1 перезапускает агент посреди возврата шлюза или бессрочно ждёт
шлюз, пропавший посреди команды.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.updates._fleet.common import LOST_AFTER_S
from awgbot.agent.updates._fleet.state import gw
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto import events as ev
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, bare, moment, releases_port, rider, upd_ack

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


def _wakes(u) -> int:
    return u.st.sched.requests.count(("wake", JOB, 0, 0))


def test_a_handed_in_revert_from_the_hold_holds_the_retried_run_while_online(make):
    """«🔁 Повторить» после отката: шлюз на связи посреди возврата из удержания держит новый ход — ни команды, ни
    ступени сервера; причина стоянки — его слот и версия, на которую он возвращается; ответ `reverted` — ход ведёт
    его сам."""
    u = _rolled(make)
    accept_apply(u.p)
    assert u.api.fleet_retry()
    u.st.tick(JOB)
    assert u.p.fleet.words("upd") == [], "ход дал команду шлюзу, который ещё возвращается"
    assert u.p.host.calls_of("update.apply") == [], "ступень сервера пошла, пока шлюз возвращается"
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == 1
    assert bare(wait.target) == VERSION, f"причина стоянки называет не версию возврата: {wait.target!r}"
    upd_ack(u.st, 1, {"id": "c1"}, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    u.st.tick(JOB)
    sent = u.p.fleet.words("upd")
    assert [s for s, _ in sent] == [1], "после ответа ход не повёл вернувшийся шлюз"
    assert sent[0][1]["id"] != "c1" and bare(sent[0][1]["target"]) == NEWER


def test_a_run_held_by_a_command_outside_tells_its_word_once_per_reason(make):
    """Ход встал за командой вне хода: причина стоянки сменилась — слово хода (его сообщение перечитывается), та же
    причина следующим тактом — без слова."""
    u = _rolled(make)
    accept_apply(u.p)
    assert u.api.fleet_retry()
    steps = len(_progress(u))
    u.st.tick(JOB)
    assert len(_progress(u)) == steps + 1, "ход встал за командой вне хода без слова"
    u.st.tick(JOB)
    assert len(_progress(u)) == steps + 1, "та же причина стоянки — второе слово хода"


def _progress(u) -> list:
    return [e for e in u.st.events.of(ev.evt_softwareUpdate_fleet_progress) if e.variant == "step"]


def test_a_handed_in_revert_from_the_hold_without_session_holds_the_run_until_the_lost_deadline(make):
    """То же без сессии: закрытие будит такт, ход стоит до `LOST_AFTER_S` от обрыва (окно — от обрыва, а не от
    повтора), затем идёт; отпуск отмечен в записи."""
    u = _rolled(make)
    c = u.api._c
    accept_apply(u.p)
    u.p.fleet.gws[1].online = False
    wakes = _wakes(u)
    rider(u.st).closed(1)
    assert _wakes(u) > wakes, "закрытие сессии посреди возврата из удержания не разбудило такт"
    u.st.tick(JOB)                                       # обрыв отмечен вне хода
    assert gw(c, 1).get("off_since"), "обрыв не отмечен"
    u.st.clock.shift(minutes=5)
    assert u.api.fleet_retry()
    u.st.tick(JOB)
    assert u.p.host.calls_of("update.apply") == [], "ступень сервера пошла, пока шлюз возвращается"
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == 1
    u.st.clock.shift(seconds=LOST_AFTER_S - 5 * 60 - 60)
    u.st.tick(JOB)
    assert u.p.host.calls_of("update.apply") == [], "ход отпустил шлюз раньше срока"
    u.st.clock.shift(seconds=60)
    u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.apply")) == 1, "по сроку ступень сервера не пошла"
    assert gw(c, 1).get("freed"), "отпуск по сроку не отмечен в записи шлюза"


def test_outside_a_run_a_handed_in_revert_from_the_hold_holds_the_queue(make):
    """Вне хода другой шлюз ниже версии сервера команды не получает, пока первый возвращается из удержания; ответ —
    получает."""
    u = _rolled(make, Gw(2, version=OLDER))
    u.st.tick(JOB)
    u.st.tick(JOB)
    assert u.p.fleet.words("upd") == [], "второй шлюз получил команду, пока первый возвращается"
    upd_ack(u.st, 1, {"id": "c1"}, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    u.st.tick(JOB)
    assert [s for s, _ in u.p.fleet.words("upd")] == [2], "после ответа первого очередь не пошла"


def test_a_hello_in_a_run_resends_an_unanswered_command_outside_and_the_run_waits_for_it(make):
    """Следование ушло (`sent`), сессия оборвалась, начался ход: приветствие отдаёт ту же команду тем же номером,
    запись остаётся `sent`, такт команд не даёт и ступени сервера нет; `accepted` — стоит; `done` — ход ведёт шлюз
    своей командой."""
    u = make(Gw(1, version=OLDER))
    for v in (OLDER, VERSION):
        u.p.gh.add(v)
    u.api.check()
    c = u.api._c
    u.st.tick(JOB)
    (_s, first), = u.p.fleet.words("upd")
    assert gw(c, 1)["state"] == "sent"
    u.p.fleet.gws[1].online = False
    rider(u.st).closed(1)
    u.p.gh.add(NEWER)
    accept_apply(u.p)
    assert u.api.fleet_start("v" + NEWER)
    u.p.fleet.gws[1].online = True
    words = rider(u.st).opened(1, OLDER)
    assert [(k, dict(b)) for k, b in words] == [("upd", first)], "приветствие в ходе не повторило команду вне хода"
    assert gw(c, 1)["state"] == "sent" and gw(c, 1)["id"] == first["id"]
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd")) == 1, "ход дал команду шлюзу, у которого команда вне хода не отвечена"
    assert u.p.host.calls_of("update.apply") == []
    wait = u.api.plan().wait
    assert wait is not None and wait.why == "outside" and wait.slot == 1 and bare(wait.target) == VERSION
    upd_ack(u.st, 1, first, "accepted", version=OLDER)
    u.st.tick(JOB)
    assert len(u.p.fleet.words("upd")) == 1 and u.p.host.calls_of("update.apply") == []
    upd_ack(u.st, 1, first, "done", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    u.st.tick(JOB)
    sent = u.p.fleet.words("upd")
    assert len(sent) == 2 and sent[1][0] == 1, "после итога команды вне хода ход не повёл шлюз"
    assert sent[1][1]["id"] != first["id"] and bare(sent[1][1]["target"]) == NEWER


def test_a_hello_in_a_run_drops_a_step_of_a_past_run(make):
    """Шаг прошлого хода (шлюз пропал посреди него, `lost`) в идущем ходе приветствием не повторяется: запись
    пуста, ход даёт свою команду новым номером."""
    u = make(Gw(1, online=False))
    for v in (VERSION, NEWER):
        u.p.gh.add(v)
    u.api.check()
    c = u.api._c
    Store(u.st.kernel).gw_put(1, {"id": "c0", "run": "old", "why": "fleet", "target": "v" + NEWER,
                                  "prev": "v" + VERSION, "state": "lost", "lost_from": "sent",
                                  "at": moment(T0 - timedelta(hours=1))})
    assert u.api.fleet_start("v" + NEWER)
    u.p.fleet.gws[1].online = True
    assert list(rider(u.st).opened(1, VERSION)) == [], "приветствие повторило шаг прошлого хода"
    assert gw(c, 1).get("state") == ""
    u.st.tick(JOB)
    (s, body), = u.p.fleet.words("upd")
    assert s == 1 and body["id"] != "c0" and bare(body["target"]) == NEWER


@pytest.mark.parametrize("record, held", [
    ({"why": "back", "state": "reverting", "pending": ""}, True),
    ({"why": "fleet", "run": "r1", "hold": True, "state": "reverting", "pending": ""}, True),
    ({"why": "back", "state": "reverting", "pending": "upd_revert"}, False),
    ({"why": "fleet", "run": "r1", "hold": True, "state": "reverting", "pending": "upd_revert"}, False),
    ({"why": "follow", "state": "sent", "off_since": moment(T0 - timedelta(minutes=20)), "freed": True}, False),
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
