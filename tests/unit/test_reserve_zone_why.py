"""Готовность принять пользователей второго сервера и память гостевого экземпляра
(reserve/compat.py: zone_why, mem_why; infra/rsvsize.py: вес гостя и потолки юнита).

Цена ошибки: гость с потолком памяти ниже своего веса встаёт на MemoryHigh и
замирает в ожидании возврата памяти — пользователи второго сервера здесь без
бота, переезд срывается по сроку; сервер, которому памяти на гостя не хватает,
объявляет себя готовым — запуск с заведомым замиранием вместо причины словами;
память, которую не удалось прочитать, читается как «не хватает» — направление
закрыто без причины.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import compat
from awgbot.infra import rsvsize, rsvzone
from tests.unit.test_reserve_zone_script import _unit_text

pytestmark = pytest.mark.unit
MB = 1024 * 1024
REAL_ZONE_WHY = compat.zone_why                       # до подмены общей фикстурой (conftest)
REAL_MEM = compat.mem_available_mb
PLAN_OK = {"dnsmasq": "yes", "python": "yes", "webhook_port": "443"}


@pytest.fixture()
def zone(monkeypatch):
    """Настоящая zone_why над подставным планом и памятью хоста."""
    box = {"plan": dict(PLAN_OK), "free": None, "reads": 0}

    def free():
        box["reads"] += 1
        return box["free"]
    monkeypatch.setattr(compat, "zone_why", REAL_ZONE_WHY)
    monkeypatch.setattr(compat, "mem_available_mb", free)
    monkeypatch.setattr(rsvzone, "plan", lambda: dict(box["plan"]))
    REAL_ZONE_WHY.__dict__.clear()
    yield box
    REAL_ZONE_WHY.__dict__.clear()


# ── вес и потолки ────────────────────────────────────────────────────────────
def test_the_process_weight_is_the_measured_one_with_a_third_on_top():
    """Замер полного процесса агента — 212 МБ RSS (гость — 193); база расчёта не меньше
    него с третью сверху, а не прежние 96."""
    assert rsvsize.GUEST_PROC_MB >= 212 * 4 / 3
    assert rsvzone.GUEST_PROC_MB == rsvsize.GUEST_PROC_MB


@pytest.mark.parametrize("db", [0, 1, 5 * MB, 64 * MB, 300 * MB, 3000 * MB])
def test_the_weight_keeps_the_base_and_its_store_on_top_of_the_process(db):
    assert rsvzone.guest_need_mb(db) == rsvsize.GUEST_PROC_MB + -(-db // MB) + rsvzone.store_mb(db)


@pytest.mark.parametrize("db", [0, 1, 5 * MB, 64 * MB, 300 * MB, 3000 * MB])
def test_the_unit_slows_the_guest_above_its_weight_long_before_it_is_killed(tmp_path, db):
    """MemoryHigh юнита — не ниже веса гостя (до него ядро процесс не тормозит), MemoryMax —
    с четвертью сверху: торможение задолго до убийства, а не порог у самого потолка."""
    mem = rsvzone.guest_memory_mb(db)
    text = _unit_text(tmp_path, GUEST_MEMORY_MB=str(mem))
    lines = dict(ln.split("=", 1) for ln in text.splitlines() if "=" in ln and not ln.startswith("#"))
    high, top = int(lines["MemoryHigh"].rstrip("M")), int(lines["MemoryMax"].rstrip("M"))
    assert top == mem
    assert high >= rsvzone.guest_need_mb(db), (high, rsvzone.guest_need_mb(db))
    assert top - high >= top // 5, "до убийства — не меньше пятой части потолка"


def test_the_floor_of_the_script_is_the_ceiling_without_a_base(tmp_path):
    """Без значения и при мусоре скрипт ставит потолок гостя без базы — тот же, что считает бот."""
    text = _unit_text(tmp_path)
    assert f"MemoryMax={rsvzone.GUEST_MEM_FLOOR_MB}M" in text
    assert rsvzone.GUEST_MEM_FLOOR_MB == rsvzone.guest_memory_mb(0)


# ── причина неготовности: память ─────────────────────────────────────────────
def test_not_enough_memory_is_a_reason_with_both_numbers(zone):
    need = rsvzone.guest_need_mb(40 * MB)
    zone["free"] = need - 1
    assert compat.zone_why(40 * MB) == (f"на сервере не хватает памяти для гостевого экземпляра: "
                                        f"нужно {need} МБ, доступно {need - 1} МБ")


def test_enough_memory_is_no_reason(zone):
    zone["free"] = rsvzone.guest_need_mb(40 * MB)
    assert compat.zone_why(40 * MB) == ""


def test_memory_that_is_not_read_is_no_reason(zone):
    """Не узнать — не значит «не хватает»: направление не закрывается без причины."""
    zone["free"] = None
    assert compat.zone_why(3000 * MB) == ""


def test_a_busy_zone_does_not_check_the_memory(zone):
    """Гость уже здесь — его память уже занята; проверять нечего (db None)."""
    zone["free"] = 1
    assert compat.zone_why(None) == ""


def test_the_base_size_is_taken_on_every_call_and_the_memory_with_the_plan(zone):
    """Память читается вместе с планом (кэш 10 минут — причина не мигает на каждом `st`),
    а размер базы второй стороны — при каждом вызове."""
    zone["free"] = rsvzone.guest_need_mb(10 * MB)
    assert compat.zone_why(10 * MB) == ""
    assert "не хватает памяти" in compat.zone_why(200 * MB)
    zone["free"] = 1
    assert compat.zone_why(10 * MB) == "", "память перечитана мимо кэша плана"
    assert zone["reads"] == 1


def test_a_plan_reason_goes_first(zone):
    zone["plan"]["dnsmasq"] = "no"
    zone["free"] = 1
    assert compat.zone_why(0) == "на сервере нет dnsmasq — резолвер зоны не поднимется"


def test_the_reason_fits_the_zone_field_of_st(zone):
    zone["free"] = 12345
    why = compat.zone_why(8000 * MB)
    assert why and compat.side("x", "4.9.0", [], 1, [], True, True, floor="4.9.0", zone=why)["zone"] == why


def test_my_side_carries_the_memory_reason_into_the_direction(zone, monkeypatch):
    """Своя сторона несёт причину в поле `zone`: направление «ко мне» закрыто словами
    «здесь: …» — тем, что уйдёт второму серверу в отказе."""
    zone["free"] = 10
    monkeypatch.setattr(compat, "caps", lambda: list(compat.CAPS))
    me = compat.my_side(ready=True, has_gateway=True, ports=[51820], db_bytes=0)
    assert me["zone"].startswith("на сервере не хватает памяти для гостевого экземпляра: нужно ")
    peer = {**me, "me": False, "name": "Alpha"}
    ok, why = compat.direction_ready(peer, me)
    assert not ok and why == f"здесь: {me['zone']}"


def test_the_host_memory_is_mem_available_without_swap(monkeypatch):
    from awgbot.infra import hostmetrics
    monkeypatch.setattr(hostmetrics, "read_ram", lambda: (42.0, 777))
    assert REAL_MEM() == 777
    monkeypatch.setattr(hostmetrics, "read_ram", lambda: None)
    assert REAL_MEM() is None
