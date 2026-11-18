"""Шаг старта `backups.restore_done`: маркер итога восстановления, который оставил сценарий вне агента, —
одно событие итога; маркер прочитан один раз.

Цена ошибки: после восстановления администратор не узнаёт, прошло ли оно и какие устройства не встали; отказ
«копия новее установленного» приходит без версий; итог повторяется на каждом перезапуске службы.
"""
from __future__ import annotations

from awgbot.agent.backups.model import LostDevice, RestoreFailed, RestoreMerge, RestoreReport

STEP = "backups.restore_done"


def run_step(b) -> None:
    steps = [s for s in b.st.built.starts if s.name == STEP]
    assert steps, f"у модуля нет шага старта {STEP}"
    steps[0].run()


def test_the_module_declares_the_restore_done_step(b):
    assert STEP in {s.name for s in b.st.built.starts}


def test_without_markers_the_step_says_nothing(b):
    run_step(b)
    assert [k for k, _ in b.events.kinds() if k.startswith("evt_backup_restore")] == [], \
        "без маркера сказан итог восстановления"


def test_a_failed_restore_of_a_newer_copy_is_told_by_its_code_once(b):
    b.marker("restore-failed", RestoreFailed(code="newer", detail="DUMMY: copy 5.0.3 > 5.0.1", version="5.0.3",
                                             installed="5.0.1"))
    run_step(b)
    ev = b.events.of("evt_backup_restore_failed")
    assert len(ev) == 1 and ev[0].fields["reason"] == "newer", "отказ восстановления не сказан кодом"
    assert ev[0].variant == ""
    run_step(b)
    assert len(b.events.of("evt_backup_restore_failed")) == 1, "итог восстановления повторён на втором старте"


def test_a_failed_restore_carries_the_system_text_apart(b):
    b.marker("restore-failed", RestoreFailed(code="swap", detail="DUMMY: mv failed", version="5.0.0", installed="5.0.0"))
    run_step(b)
    f = b.events.of("evt_backup_restore_failed")[0].fields
    assert f["reason"] == "swap" and "DUMMY: mv failed" in str(f.get("os", "")), "текст системы не отдельной строкой"


def test_a_done_restore_names_the_devices_that_did_not_come_back(b):
    merge = RestoreMerge(line="same", empty=True, created_at="2026-01-10 09:00", slots=[],
                         lost=[LostDevice(device="Phone", profile="Ann", address="192.0.2.10")], expired=0,
                         blocked=["192.0.2.20"])
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", source="awg-backup.tar.gpg", merge=merge))
    run_step(b)
    ev = b.events.of("evt_backup_restore_done")
    assert len(ev) == 1, "итог восстановления не сказан"
    f = ev[0].fields
    assert f["lost_devices"] == ["Phone"] and f["lost_addresses"] == ["192.0.2.10"], \
        "итог не называет устройства, которые не встали"
    assert f["gateways"] == [] and f["cases"] == []
    assert b.events.of("evt_backup_restore_failed") == []
    run_step(b)
    assert len(b.events.of("evt_backup_restore_done")) == 1, "итог восстановления повторён на втором старте"
