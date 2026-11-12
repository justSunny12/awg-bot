"""Тела гостя, пакета переезда и канала Telegram пары — функциями модулей агента:
свойства, на которые опираются соседи прежнего слоя.

- отказ гостю действия хоста ставится на объект сервисов: имя из HOST_ONLY,
  позванное другим телом резерва через `self`, отказывает, а не действует;
- `guest` у сервисов — свойство, а не метод: его читают `getattr(self, "guest", False)`;
- нарезка пакета видит потолки канала, подменённые на прежнем модуле `util.pairproto`;
- срок, подменённый на прежнем пути модуля (как делает стенд), доходит до тела;
- пакет пульта отдаёт те же объекты, что модуль агента.

Цена ошибки: отказ, вставший только на класс или на копию модуля, — гость на резерве
меняет поколение ключей основы или трогает хост резерва; `guest`, ставший методом, —
всегда истина, и основа ведёт себя как гость; подмена потолка, не дошедшая до
нарезки, — проверка размера пакета в тестах зелёная даром; срок стенда, не дошедший
до тела, — быстрый уровень идёт на боевых сроках.
"""
from __future__ import annotations

import importlib
import inspect
import types

import pytest

from awgbot.common import config
from awgbot.domain.services.types import ServiceError

pytestmark = pytest.mark.integration


# ── отказы гостю ─────────────────────────────────────────────────────────────

def test_a_host_only_name_called_by_another_reserve_body_through_self_refuses_the_guest(services, monkeypatch):
    from awgbot.agent.reserve.guest import guest as guest_mod
    from awgbot.domain.services.reserve import keys as keys_mod
    monkeypatch.setattr(config, "GUEST", True)
    services.rsv_put("rsv_keys", {"m": "DUMMY-m", "m_gen": 3, "k": "DUMMY-k", "k_gen": 5})
    assert services.guest_install_refusals() == []
    assert "reserve_new_generation" in guest_mod.HOST_ONLY
    assert "reserve_new_generation" in vars(services), "отказ — на объекте сервисов, как прежде"
    assert type(services).reserve_new_generation is keys_mod.ReserveKeysMixin.reserve_new_generation
    # тело резерва из другого модуля зовёт reserve_new_generation через self — до отказа
    with pytest.raises(ServiceError) as e:
        services.reserve_keys_after_foreign_open({"kind": "button", "go_sent": False}, by_out=True, why="DUMMY")
    assert str(e.value) == guest_mod.GUEST_REFUSED
    keys = services.rsv_get("rsv_keys")
    assert (keys["m_gen"], keys["k_gen"], keys["k"]) == (3, 5, "DUMMY-k"), "поколение ключей не тронуто"


def test_a_services_object_without_refusals_keeps_the_real_methods(services):
    assert "reserve_new_generation" not in vars(services)


def test_guest_on_services_is_a_property_that_follows_the_flag(services, monkeypatch):
    from awgbot.domain.services import Services
    assert isinstance(inspect.getattr_static(Services, "guest"), property)
    monkeypatch.setattr(config, "GUEST", False)
    assert getattr(services, "guest", None) is False
    monkeypatch.setattr(config, "GUEST", True)
    assert getattr(services, "guest", None) is True


# ── пакет ────────────────────────────────────────────────────────────────────

def test_the_package_size_check_sees_the_line_limits_patched_on_the_previous_module(monkeypatch):
    from awgbot.agent.reserve.package import package
    from awgbot.util import pairproto
    blob = b"\x00" * 8                                    # 16 знаков hex
    assert package.pkg_too_big(blob) == ""
    monkeypatch.setattr(pairproto, "MAX_BLOB", 4)
    monkeypatch.setattr(pairproto, "MAX_CHUNKS", 2)
    assert package.pkg_too_big(blob), "четыре части при потолке в две — пакет не уложится"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


def test_the_batch_time_patched_on_the_previous_path_reaches_the_retry_pause(monkeypatch):
    old = importlib.import_module("awgbot.domain.services.reserve.package")
    clock = _Clock()
    monkeypatch.setattr(old, "time", clock)
    monkeypatch.setattr(old, "PKG_BATCH_SECONDS", 3)       # так сжимает сроки стенд
    dropped = []
    obj = types.SimpleNamespace(reserve_jrn_snap_dropped=lambda: dropped.append(1))
    old.ReservePackageMixin.reserve_pkg_bad(obj, 7, "DUMMY")
    assert vars(obj)["_rsv_pkg_retry_at"] == clock.now + 3 and dropped == [1]
    old.ReservePackageMixin.reserve_pkg_bad(obj, 7, "DUMMY")
    assert vars(obj)["_rsv_pkg_retry_at"] == clock.now + 6, "второй отказ — удвоенный отступ"


# ── канал Telegram ───────────────────────────────────────────────────────────

def test_the_pult_package_gives_the_same_objects_as_the_agent_module():
    from awgbot.agent.channels.telegram.pult import peer, primary
    from awgbot.domain.services.reserve import pult
    from awgbot.domain.services.reserve import outbound_return
    assert pult.hook_failing is primary.hook_failing and pult.PULT_AFTER_S is primary.PULT_AFTER_S
    assert pult.ReservePultPrimaryMixin is primary.ReservePultPrimaryMixin
    assert pult.ReservePultPeerMixin is peer.ReservePultPeerMixin
    # порог свежести ошибки доставки — один, у модуля канала: своих имён у пульта и рычага нет
    assert not hasattr(primary, "FORCE_HOOK_ERR_S") and not hasattr(outbound_return, "FORCE_HOOK_ERR_S")


def test_the_tg_retry_time_patched_on_the_previous_path_is_the_one_the_body_reads(monkeypatch):
    from awgbot.agent.channels.telegram.tgwait import inbound_tgwait
    old = importlib.import_module("awgbot.domain.services.reserve.inbound_tgwait")
    monkeypatch.setattr(old, "TG_RETRY_S", 5)
    assert inbound_tgwait.TG_RETRY_S == 5
    assert "TG_RETRY_S" in inbound_tgwait._tick_tg_wait.__code__.co_names
