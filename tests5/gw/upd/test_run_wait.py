"""Ступень шлюза: свобода перепроверяется после паузы перед установкой, отказ службы хоста, после которого ничего
не встанет, — сразу неудача; новый процесс отвечает, только когда установщик свободен.

Цена ошибки: задание, вставшее за паузу, обрывается установкой; отказ запуска установщика ждётся как занятость и
доходит до сервера через 10 минут словом «занят»; новый процесс, поднятый посреди чужой установки, отвечает
«не встала», а установщик вот-вот поставит выпуск.
"""
from __future__ import annotations

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import HostRefusal

from ._make import SERVER, UPD_ID, applied, restart, upd_word


def _terminal(w):
    return lambda: any(a[1] != "accepted" for a in w.scene.acks(UPD_ID))


def test_a_job_started_during_the_pause_holds_the_install(w):
    w.scene.jobs = [(), ("routeprov",)]                 # проверка — свободно, после паузы — задание
    left: list[int] = []

    def answer(target, hold="", goal=""):
        left.append(len(w.scene.jobs))
        w.scene._seen(None)
    w.scene.updates.reset("apply").answer_with("apply", answer)
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(left)), "установка не началась"
    w.p.halt()
    assert left == [0], "установка ушла, пока шло задание"


def test_a_refused_spawn_is_failed_host_at_once(w):
    w.scene.apply_error = HostRefused(HostRefusal(op="update.apply", code="failed", why="spawn",  # type: ignore[arg-type]
                                                  detail="", path=""))
    w.p.word("upd", upd_word())
    assert w.p.until(_terminal(w))
    w.p.halt()
    assert w.scene.acks(UPD_ID)[-1][1:] == ("failed", "host")
    assert len(w.scene.applies()) == 1, "отказ запуска ждали как занятость"


def test_a_new_process_answers_only_when_the_installer_is_free(w):
    applied(w.st, w.scene, w.p)
    p2 = restart(w.st, w.scene, w.p)                    # версия прежняя: ступень не встала
    w.scene.guard = False
    w.scene.busy = [True, True, True]
    p2.part.opened(SERVER)
    assert p2.until(_terminal(w)), "итог не сказан"
    p2.halt()
    assert w.scene.busy == [], "ответ ушёл, пока установщик занят"
    assert w.scene.acks(UPD_ID)[-1][1:] == ("rolled_back", "not_applied")
