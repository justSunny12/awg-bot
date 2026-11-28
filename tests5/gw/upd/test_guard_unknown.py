"""Состояние сторожа обновления не узнано (служба хоста молчит в окне ожидания сторожа): шлюз занят, «готово» нет.

Цена ошибки: служба хоста перезапускается, пока новый процесс ждёт снятия сторожа, — и шлюз отвечает серверу «готово»
по незнанию; сервер ведёт набор дальше, а сторож потом откатывает шлюз — набор считает шлюз обновлённым на прежней
версии.
"""
from __future__ import annotations

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.model import GuardMinutes
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Max

from ._make import SERVER, TARGET_V, UPD_ID, applied, installed_as, restart


def _unknown() -> HostRefused:
    return HostRefused(HostRefusal(op="update.state", code="unavailable", why="connect", detail="DUMMY"))  # type: ignore[arg-type]


def _new_process(w):
    applied(w.st, w.scene, w.p)
    installed_as(w.mp, w.scene, TARGET_V)
    return restart(w.st, w.scene, w.p)


def test_an_unknown_guard_for_a_few_polls_gives_no_done_until_it_is_read_as_down(w):
    p2 = _new_process(w)
    w.scene.busy = [_unknown(), _unknown(), _unknown()]           # три опроса сторожа подряд — служба хоста молчит
    w.scene.guard = False
    w.scene.trail.clear()
    p2.part.opened(SERVER)
    assert p2.until(lambda: bool(w.scene.acks(UPD_ID)) and w.scene.acks(UPD_ID)[-1][1] == "done"), \
        "сторож снят и прочитан — а «готово» не ушло"
    p2.halt()
    asked = [c for c in w.scene.updates.calls if c.op == "install"]
    trail = w.scene.trail
    assert "guard:False" in trail and trail.index("ack:done") > trail.index("guard:False"), \
        f"«готово» до того, как сторож прочитан снятым: {trail}"
    assert len(asked) >= 4, f"«готово» после {len(asked)} опросов сторожа — неузнанные приняты за «снят»"


def test_a_guard_unknown_for_the_whole_window_gets_no_done(w):
    p2 = _new_process(w)
    w.scene.busy = [_unknown()] * 10_000                           # служба хоста молчит всё окно
    p2.part.opened(SERVER)
    window = 60 * next(m.n for m in GuardMinutes.__metadata__ if isinstance(m, Max))     # самое длинное окно
    assert p2.until(lambda: sum(p2.waiter.asked) >= window), "окно сторожа не выждано"
    p2.halt()
    assert "done" not in [a[1] for a in w.scene.acks(UPD_ID)], "сторож так и не узнан — а «готово» ушло"
