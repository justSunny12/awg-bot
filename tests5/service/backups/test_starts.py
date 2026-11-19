"""Шаг старта `backups.restore_done`: маркер итога восстановления, который оставил сценарий вне агента, —
одно событие итога; маркер прочитан один раз.

Цена ошибки: после восстановления администратор не узнаёт, прошло ли оно и какие устройства не встали; отказ
«копия новее установленного» приходит без версий; итог повторяется на каждом перезапуске службы.
"""
from __future__ import annotations

from awgbot.agent.backups.model import LostDevice, RestoreFailed, RestoreMerge, RestoreReport, SlotPlan

from ._make import at, channel, slot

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
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", source="awg-backup.tar.gpg", merge=merge),
             profile_ids=(7,))
    run_step(b)
    ev = b.events.of("evt_backup_restore_done")
    assert len(ev) == 1, "итог восстановления не сказан"
    f = ev[0].fields
    assert f["lost_devices"] == ["Phone"] and f["lost_addresses"] == ["192.0.2.10"], \
        "итог не называет устройства, которые не встали"
    assert f["lost_profiles"] == [{"id": 7, "name": "Ann"}], "итог не называет профиль не вставшего устройства"
    assert f["gateways"] == [] and f["cases"] == []
    assert b.events.of("evt_backup_restore_failed") == []
    run_step(b)
    assert len(b.events.of("evt_backup_restore_done")) == 1, "итог восстановления повторён на втором старте"


# ── ожидание шлюзов после восстановления ─────────────────────────────────────

def _done_with_slots(b, *slots: int, empty: bool = False) -> None:
    merge = RestoreMerge(line="same", empty=empty, created_at="2026-01-10 09:00",
                         slots=[SlotPlan(slot=n, case="same", name=f"Gw{n}", link_if=f"awglink{n}") for n in slots],
                         lost=[])
    b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", source="awg-backup.tar.gpg", merge=merge))


def test_a_gateway_that_comes_back_is_told_once(b):
    b.w.slots = [slot(1), slot(2)]
    _done_with_slots(b, 1, 2)
    run_step(b)
    assert b.events.of("evt_backup_gateway_back") == [], "шлюз «вернулся», не выйдя на связь"
    b.w.channels[1] = channel(1, online=True, seen_at=at(b.st.clock.now()))
    b.st.tick("backups.restore_wait")
    back = b.events.of("evt_backup_gateway_back")
    assert [e.fields["slot"]["id"] for e in back] == [1], "вышедший на связь шлюз не сказан"
    b.st.tick("backups.restore_wait")
    assert len(b.events.of("evt_backup_gateway_back")) == 1, "выход шлюза на связь сказан второй раз"


def test_a_gateway_online_at_the_start_is_back_at_once(b):
    b.w.slots = [slot(1)]
    b.w.channels[1] = channel(1, online=True, seen_at=at(b.st.clock.now()))
    _done_with_slots(b, 1)
    run_step(b)
    assert [e.fields["slot"]["id"] for e in b.events.of("evt_backup_gateway_back")] == [1]
    b.st.clock.shift(minutes=16)
    b.st.tick("backups.restore_wait")
    assert b.events.of("evt_backup_gateway_not_back") == [], "вернувшийся шлюз сказан и «не вернувшимся»"


def test_gateways_that_do_not_come_back_are_told_once_each(b):
    b.w.slots = [slot(1), slot(2)]
    _done_with_slots(b, 1, 2)
    run_step(b)
    b.st.clock.shift(minutes=14)
    b.st.tick("backups.restore_wait")
    assert b.events.of("evt_backup_gateway_not_back") == [], "срок ожидания шлюзов вышел раньше"
    b.st.clock.shift(minutes=1)
    b.st.tick("backups.restore_wait")
    gone = b.events.of("evt_backup_gateway_not_back")
    assert sorted(e.fields["slot"]["id"] for e in gone) == [1, 2], "не вернувшийся шлюз не сказан по разу на слот"
    assert {e.variant for e in gone} == {"same_link"}
    b.st.tick("backups.restore_wait")
    assert len(b.events.of("evt_backup_gateway_not_back")) == 2, "не вернувшийся шлюз сказан второй раз"


def test_on_an_empty_server_a_gateway_that_does_not_come_back_has_its_own_way(b):
    b.w.slots = [slot(1)]
    _done_with_slots(b, 1, empty=True)
    run_step(b)
    b.st.clock.shift(minutes=15)
    b.st.tick("backups.restore_wait")
    assert [e.variant for e in b.events.of("evt_backup_gateway_not_back")] == ["empty_server"]


def test_the_interface_traces_of_the_restored_copy_go_to_the_bot(b):
    """Файл следов интерфейса, оставленный сценарием восстановления, — боту через модуль канала, один раз."""
    (b.data / "restore-ui.json").write_bytes(b'{"DUMMY": 1}')
    _done_with_slots(b)
    run_step(b)
    puts = b.w.telegram.calls_of("ui_put")
    assert len(puts) == 1 and puts[0]["scope"] == "all", "следы интерфейса восстановленной копии не отданы боту"
    assert b.w.ui_got == b'{"DUMMY": 1}', "боту отданы не те байты"
    assert not (b.data / "restore-ui.json").exists(), "отданный боту файл следов остался"


def test_without_the_bot_the_interface_traces_wait(b):
    (b.data / "restore-ui.json").write_bytes(b'{"DUMMY": 1}')
    b.w.telegram.reset("ui_put").refuse("ui_put", "failed", {"why": "no_adapter"})
    _done_with_slots(b)
    run_step(b)
    assert (b.data / "restore-ui.json").exists(), "файл следов пропал, хотя бот его не принял"
