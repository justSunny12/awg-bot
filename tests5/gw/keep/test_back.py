"""Возврат копии настроек с сервера (`gw/keep/back.py`; слово `keep_back`): вопросов нет — блок прежнего устройства
и блок этой машины на чистой установке ложатся молча, блок этой машины на поправленной здесь установке не ложится —
своё уходит серверу; сбой применения ничего не теряет; счёт месяца линка — `gw.host.month_merge`; файервол из копии
ждёт перевыставления обвязки.

Цена ошибки: замена шлюза ждёт ответа человека, которого никто не спросит, — новая машина без правил SSH-доступа
прежней, а своё (умолчания) не уходит; поправленные здесь правила той же машины затёрты копией сервера; копия легла
наполовину и своё ушло серверу поверх единственной копии; счёт месяца начинается с нуля после переустановки.
"""
from __future__ import annotations

from typing import get_args

from pathlib import Path

from awgbot.agent.gw.host.model import Reasserted
from awgbot.agent.wire.gwchan import keep
from awgbot.proto.errors import ApiError

from ._make import (AT, DEFAULT_SAVED, MONTH, NOT_RETURNED, OWN_FW, OWN_SAVED, RETURNED, SRV_FW, SRV_SAVED, TOUCHED,
                    Rig, items)


def _fw_of(tmp: Path, saved) -> dict[str, str]:
    """Строки `fw` блока, который шлюз собирает из `saved` (путь «туда»: форма — дело тела)."""
    other = Rig(tmp)
    other.scene.saved = saved
    other.session("ok", "")
    other.tick()
    return dict(keep.clean(other.scene.blocks()[-1]["items"]).fw)


def _last_fw(rig) -> dict[str, str]:
    got = rig.scene.blocks()
    assert got, "своё серверу не ушло"
    return dict(keep.clean(got[-1]["items"]).fw)


def test_the_module_has_no_question_port():
    from awgbot.agent.gw.keep import serves as keep_serves
    assert not hasattr(keep_serves, "Asker") and not hasattr(keep_serves, "Past")


# ── чистая установка того же устройства — молча ──────────────────────────────

def test_a_clean_install_of_the_same_device_takes_its_block_silently(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    it = items(fw)
    rig.open()
    rig.back(it, why="same", traffic=keep.Traffic(month=MONTH, rx=500, tx=600))
    s = rig.scene
    assert s.saved == OWN_SAVED, "правила SSH-доступа из копии не встали"
    assert s.calls("gwhost.month_merge") == [{"month": MONTH, "rx": 500, "tx": 600}]
    [ev] = rig.events.of(RETURNED)
    assert ev.fields["groups"] and set(ev.fields["groups"]) <= set(keep.KeepGroup.__args__), ev.fields
    assert ev.fields.get("at") == AT
    assert "keep_fw" in [a["why"] for a in s.calls("gwhost.reassert")], "файервол из копии без перевыставления"


def test_after_a_silent_return_the_own_block_goes_and_carries_the_returned_settings(rig):
    rig.open()
    rig.back(items(SRV_FW), why="same")
    rig.tick()
    got = rig.scene.blocks()
    assert got and dict(keep.clean(got[-1]["items"]).fw) == SRV_FW, got[-1:]


def test_a_block_differing_only_in_the_filter_names_only_its_group(rig):
    rig.open()
    rig.back(items({**dict(keep.clean({"fw": {}}).fw), "SSH_FILTER": "1"}), why="same")
    [ev] = rig.events.of(RETURNED)
    assert list(ev.fields["groups"]) == ["ssh_filter"], ev.fields


def test_the_block_carries_no_settings_and_no_mail(rig):
    """Настройки наблюдения и почта шлюза — от сервера документом: в копии их нет, и вернуть её их не может."""
    rig.session("ok", "")
    rig.tick()
    blk = rig.scene.blocks()[-1]
    assert set(blk["items"]) == {"fw"}, blk["items"]
    assert set(get_args(keep.KeepGroup)) == {"ssh_tunnel", "ssh_filter", "ssh_allow"}


# ── блок другого устройства — молча, чистота не важна ───────────────────────

def test_a_block_of_another_device_is_applied_silently_on_a_touched_install(rig):
    """Выбор «переносить ли настройки» сделан на сервере при запуске замены: шлюз не ждёт ответа и берёт блок даже
    поверх своих правок."""
    rig.scene.saved = OWN_SAVED
    rig.open()
    rig.back(items(SRV_FW), why="device", traffic=keep.Traffic(month=MONTH, rx=500, tx=600))
    assert rig.scene.saved == SRV_SAVED, "блок прежнего устройства не применён"
    [ev] = rig.events.of(RETURNED)
    assert ev.fields["groups"] and ev.fields.get("at") == AT, ev.fields
    assert rig.scene.calls("gwhost.month_merge") == [{"month": MONTH, "rx": 500, "tx": 600}]
    assert _last_fw(rig) == SRV_FW, "итог применения не ушёл серверу сразу"


def test_a_block_of_another_device_is_applied_on_a_clean_install_too(rig):
    rig.open()
    rig.back(items(SRV_FW), why="device")
    assert rig.scene.saved == SRV_SAVED and len(rig.events.of(RETURNED)) == 1


def test_the_same_block_again_is_equal_to_the_own_and_is_not_applied_twice(rig):
    rig.scene.saved = OWN_SAVED
    rig.open()
    rig.back(items(SRV_FW), why="device")
    rig.close()
    rig.open()
    rig.back(items(SRV_FW), why="device", at="2026-01-11T03:00:00+03:00")
    assert len(rig.scene.calls("gwssh.saved_put")) == 1 and len(rig.events.of(RETURNED)) == 1


# ── блок этой машины на поправленной установке — своё остаётся ───────────────

def test_the_same_device_touched_here_keeps_its_own_and_sends_it(rig, tmp_path):
    own = _fw_of(tmp_path / "own", TOUCHED)
    rig.scene.saved = TOUCHED
    rig.open()
    rig.back(items(SRV_FW), why="same")
    assert rig.scene.saved == TOUCHED and rig.scene.calls("gwssh.saved_put") == [], "правки здесь затёрты копией"
    assert rig.events.of(RETURNED) == [] and rig.events.of(NOT_RETURNED) == [], "о неприменённой копии сказано"
    assert _last_fw(rig) == own, "своё не ушло серверу сразу"
    assert rig.api.state().synced is True


def test_a_block_equal_to_the_own_settings_applies_nothing(rig, tmp_path):
    other = Rig(tmp_path / "own")
    other.scene.saved = OWN_SAVED
    own = other.synced()
    rig.scene.saved = OWN_SAVED
    rig.open()
    rig.back(own, why="device")
    assert rig.scene.calls("gwssh.saved_put") == [] and rig.events.of(RETURNED) == []
    assert _last_fw(rig) == OWN_FW


def test_the_same_machine_reinstalled_with_the_same_settings_takes_only_the_count(rig, tmp_path):
    """Та же машина поставлена заново и SSH-доступ не правили — сервер отдаёт блок (`why: same`) со счётом месяца:
    счёт переносится, применять нечего (блок равен своему), события нет, своё уходит серверу."""
    other = Rig(tmp_path / "own")
    other.scene.saved = OWN_SAVED
    own = other.synced()
    rig.scene.saved = OWN_SAVED
    rig.open()
    rig.back(own, why="same", traffic=keep.Traffic(month=MONTH, rx=500, tx=600))
    s = rig.scene
    assert s.calls("gwhost.month_merge") == [{"month": MONTH, "rx": 500, "tx": 600}]
    assert s.calls("gwssh.saved_put") == [] and rig.events.of(RETURNED) == [] and rig.events.of(NOT_RETURNED) == []
    assert _last_fw(rig) == OWN_FW and rig.api.state().synced is True


def test_a_server_restored_from_a_copy_confirms_its_block_and_the_gateway_sends_its_own(rig):
    """После восстановления сервер держит блок из копии и отвечает на привет `keep_ok` с его отпечатком: шлюз ничего
    не применяет и шлёт свои настройки."""
    rig.scene.saved = OWN_SAVED
    rig.session("ok", keep.print_(items(SRV_FW)))
    rig.tick()
    assert rig.scene.saved == OWN_SAVED
    assert rig.scene.blocks() and dict(keep.clean(rig.scene.blocks()[-1]["items"]).fw) == OWN_FW


# ── сбой применения ничего не теряет ─────────────────────────────────────────

def test_ssh_access_that_does_not_pass_loses_nothing_and_sends_nothing(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.scene.fail["gwssh.saved_put"] = ApiError("invalid", {"field": "allow"})
    rig.open()
    rig.back(items(fw), why="same")
    rig.tick()
    assert rig.scene.saved == DEFAULT_SAVED, rig.scene.saved
    assert rig.scene.blocks() == [], "после сбоя своё ушло поверх копии сервера"
    [ev] = rig.events.of(NOT_RETURNED)
    assert ev.fields["reason"] == "ssh", ev.fields
    assert rig.events.of(RETURNED) == []


def test_ssh_access_that_cannot_be_read_returns_nothing(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.open()
    rig.scene.fail["gwssh.saved"] = ApiError("failed", {"why": "host"})
    rig.back(items(fw), why="same")
    assert rig.scene.calls("gwssh.saved_put") == [] and rig.events.of(RETURNED) == []


def test_a_failed_block_of_another_device_keeps_the_server_block(rig):
    """Блок не лёг — своё серверу не уходит (единственная копия правил прежней машины — на сервере), повтор — новой
    сессией."""
    rig.scene.saved = OWN_SAVED
    rig.open()
    rig.scene.fail["gwssh.saved_put"] = ApiError("failed", {"why": "host"})
    rig.back(items(SRV_FW), why="device")
    assert rig.scene.saved == OWN_SAVED
    [ev] = rig.events.of(NOT_RETURNED)
    assert ev.fields["reason"] == "ssh", ev.fields
    rig.tick()
    assert rig.scene.blocks() == [], "блок сервера затёрт своим после неудачного применения"
    rig.close()
    del rig.scene.fail["gwssh.saved_put"]
    rig.open()
    rig.back(items(SRV_FW), why="device")
    assert rig.scene.saved == SRV_SAVED and _last_fw(rig) == SRV_FW, "повтор новой сессией не применил блок"


# ── файервол ждёт обвязку ────────────────────────────────────────────────────

def test_a_firewall_that_waits_for_the_plumbing_is_finished_by_the_tick_once(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.scene.reasserted = Reasserted(state="timeout")
    rig.open()
    rig.back(items(fw=fw), why="same")
    assert rig.api.state().fw_pending is True, "файервол записан, а отметка «ждёт обвязку» не стоит"
    rig.scene.reasserted = Reasserted(state="done")
    before = len(rig.scene.calls("gwhost.reassert"))
    rig.tick()
    whys = [a["why"] for a in rig.scene.calls("gwhost.reassert")[before:]]
    assert whys == ["keep_fw"], whys
    assert rig.api.state().fw_pending is False
    rig.tick()
    assert len(rig.scene.calls("gwhost.reassert")) == before + 1, "второй такт перевыставил обвязку снова"


def test_a_busy_plumbing_also_leaves_the_firewall_waiting(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.scene.fail["gwhost.reassert"] = ApiError("busy", {"why": "applying"})
    rig.open()
    rig.back(items(fw=fw), why="same")
    assert rig.api.state().fw_pending is True
    assert rig.scene.saved == OWN_SAVED, "занятая обвязка откатила записанный файервол"
