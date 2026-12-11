"""Кто переехал: план завершения — чтение по отметкам базы (свежесть — забота вызывающего, бот зовёт внеочередной
опрос перед ним), само завершение перечитывает связь внеочередным опросом трафика; опрос не удался — суд по базе.

Цена ошибки: устройство, подключившееся к новому интерфейсу после последнего такта опроса, названо среди тех, кто
перестанет работать; план, показанный пачкой чтений под снимком базы, пишет — и снимок закрывается ошибкой; сбой
опроса роняет завершение, хотя суд по базе возможен.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError, HostRefusal

from ._make import NEXT


def _moving(w):
    p = w.user(700, "Ann")
    d1, d2 = w.dev(p, "Dev0"), w.dev(p, "Dev1")
    w.started()
    return w.twin(d1), w.twin(d2)


def _admin(w, fn):
    with w.admin_as():
        return fn()


def test_the_plan_reads_the_base_and_does_not_poll(w):
    t1, t2 = _moving(w)
    w.traffic.fresh(t1)                                  # подключился к новому интерфейсу после последнего опроса
    fp = w.migration.finish_plan()
    assert w.traffic.api.calls_of("poll_now") == [], "чтение плана позвало действие с записью"
    assert fp.dropped == [t1, t2], "план судит не по отметкам базы"


def test_the_plan_after_the_extra_poll_names_the_fresh_link(w):
    """Порядок бота: внеочередной опрос, затем пачка чтений плана под снимком базы — без записи под ним."""
    t1, t2 = _moving(w)
    w.traffic.fresh(t1)
    w.traffic.api.poll_now()
    with w.kernel.snapshot():
        fp = w.migration.finish_plan()
    assert fp.dropped == [t2], "переехавшее после опроса устройство названо среди тех, кто перестанет работать"


def test_the_finish_rereads_the_link_before_judging_who_moved(w):
    t1, t2 = _moving(w)
    w.traffic.fresh(t1)
    got = _admin(w, w.migration.finish)
    assert (got.dropped, got.failed, got.promoted) == ([t2], [], NEXT), \
        "завершение назвало переехавшее после опроса устройство потерявшим связь"


def test_the_plan_and_the_finish_name_the_same_devices(w):
    t1, t2 = _moving(w)
    w.traffic.fresh(t1)
    w.traffic.api.poll_now()
    plan = w.migration.finish_plan()
    got = _admin(w, w.migration.finish)
    assert plan.dropped == got.dropped == [t2]


@pytest.mark.parametrize("err", [
    ApiError("unavailable", {"via": "agent"}),
    HostRefused(HostRefusal(op="iface.show", code="failed", why="exit", detail="DUMMY")),
    RuntimeError("DUMMY"),
], ids=["api", "host", "other"])
def test_a_failed_poll_falls_back_to_the_kept_marks_without_a_refusal(w, err):
    t1, t2 = _moving(w)
    w.traffic.online(t2)                                 # отметка, которую опрос уже записал в базу
    w.traffic.fresh(t1)                                  # а это рукопожатие опрос так и не прочитал

    def boom() -> None:
        raise err
    w.traffic.api.reset("poll_now").answer_with("poll_now", boom)
    got = _admin(w, w.migration.finish)
    assert (got.dropped, got.failed, got.promoted) == ([t1], [], NEXT), "отказ опроса сорвал завершение"
