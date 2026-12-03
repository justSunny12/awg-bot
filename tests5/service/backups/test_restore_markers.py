"""Маркеры итога и отказа восстановления: кто их говорит и когда они убираются.

Цена ошибки: отказ записи события терял итог восстановления насовсем (маркер убран до выпуска); маркер, который
не убрался, говорился на каждом такте; такт уборки, сказавший отказ нового запуска раньше итога прежнего
восстановления (доведённого перед ним по журналу), путал их порядок.
"""
from __future__ import annotations

import json
import os
import pathlib

import pytest

from awgbot.agent.backups.model import RestoreFailed

from ._make import PHRASE
from .test_restore_busy import deferred

FAILED = "evt_backup_restore_failed"
DONE = "evt_backup_restore_done"
STEP = "backups.restore_done"


def failed_marker(b, code: str = "merge"):
    return b.marker("restore-failed", RestoreFailed(code=code, detail="DUMMY", version="", installed="5.0.0"))


def done_marker(b) -> pathlib.Path:
    path = b.data / "restore-done.json"
    path.write_text(json.dumps({"created_at": "", "merge": None}))
    return path


def start(b) -> None:
    [step] = [s for s in b.st.built.starts if s.name == STEP]
    step.run()


def said(b) -> list[str]:
    return [k for k, _ in b.events.kinds() if k in (FAILED, DONE)]


@pytest.mark.parametrize("asked", ["sweep", "ready"])
def test_beside_a_result_marker_only_the_start_tells_both_in_the_order_written(b, asked):
    if asked == "ready":                                 # принятый запуск, установщик свободен — сверка
        b.phrase(PHRASE)
        b.api.restore(deferred(b))
        b.w.installer_done()
    done, failed = done_marker(b), failed_marker(b)
    os.utime(failed, ns=(10**18, 10**18))
    os.utime(done, ns=(2 * 10**18, 2 * 10**18))
    if asked == "sweep":
        b.st.tick("backups.sweep")
    else:
        assert b.api.restore_ready("").running is False
    assert said(b) == [] and done.exists() and failed.exists(), "отказ сказан мимо шага старта"
    start(b)
    assert said(b) == [FAILED, DONE], "маркеры сказаны не в порядке записи"
    assert not done.exists() and not failed.exists()


def test_a_refused_event_write_keeps_the_marker_for_the_next_tick(b, monkeypatch):
    marker = failed_marker(b)

    def refused(*_a, **_kw):
        raise RuntimeError("DUMMY write refused")

    with monkeypatch.context() as m:
        m.setattr(b.events, "emit", refused)
        with pytest.raises(RuntimeError):
            b.st.tick("backups.sweep")
    assert marker.exists(), "отказ записи события потерял маркер"
    b.st.tick("backups.sweep")
    assert said(b) == [FAILED] and not marker.exists()


@pytest.mark.parametrize("where", ["sweep", "start"])
def test_a_marker_that_does_not_go_away_is_not_told_twice(b, monkeypatch, where):
    marker = failed_marker(b)
    unlink = pathlib.Path.unlink

    def stuck(self, *a, **kw):
        if self.name == marker.name:
            raise PermissionError("DUMMY")
        return unlink(self, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(pathlib.Path, "unlink", stuck)
        for _ in range(2):
            b.st.tick("backups.sweep") if where == "sweep" else start(b)
        assert said(b) == [] and marker.exists(), "маркер, который не убрался, сказан"
    b.st.tick("backups.sweep") if where == "sweep" else start(b)
    assert said(b) == [FAILED] and not marker.exists()
