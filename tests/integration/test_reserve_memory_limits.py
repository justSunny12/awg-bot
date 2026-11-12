"""Потолки памяти зоны резерва от размера данных основы: процесс открытия
(MemoryMax юнита от размера guest.pkg — его называет агент, юнит ставит служба
хоста, `rsvzone.open_memory_mb`), гость (юнит гостя — MemoryMax от
размера базы, `rsvzone.guest_memory_mb`, процесс открытия передаёт его скрипту
зоны в GUEST_MEMORY_MB при --take; в нём — и хранилище гостя целиком, `rsvzone.store_mb`:
страницы tmpfs, записанные гостем, числятся в memory cgroup его юнита), предупреждение
в карточке резерва о большом пакете (больше 64 МБ, «около» — база в пакете сжата).

Скрипт гоняется bash'ем по функции write_units (обвязка `_unit_text` из
test_reserve_zone_script), обёртка `rsvzone.take` — через core над подставным хостом.

Цена ошибки: потолки, не связанные с размером базы (192M и 160M при базе в
сотни мегабайт, она в tmpfs и копией в памяти процесса), — процесс открытия
или гость убиты OOM посреди аварийного переезда, когда чинить уже поздно;
потолок ниже прежнего для маленькой базы — то же самое там, где раньше
работало; потолок гостя без его хранилища — запись в tmpfs съедает память
процесса, и OOM приходит при базе, которая в хранилище влезла; мусор в
GUEST_MEMORY_MB в юните — гость не стартует вовсе; админ резерва не знает, что
переезд к нему потребует столько памяти.
"""
from __future__ import annotations

import pytest

from awgbot.bot.texts.reserve.section import card_text
from awgbot.common import config
from awgbot.infra import rsvzone

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_hosting import host
from tests.unit.test_reserve_zone_script import _unit_text

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]
MB = 1024 * 1024


# база не известна — от пакета: 128 + 4 × пакет (формат 2: срез двоичной части и расшифровка — до четырёх копий сжатого)
@pytest.mark.parametrize("size, want", [(0, 192), (10 * MB, 192), (30 * MB, 248), (100 * MB, 528), (100 * MB + 1, 532)])
def test_the_open_process_ceiling_grows_with_the_package_but_not_below_the_old_one(size, want):
    assert rsvzone.open_memory_mb(size) == want


# вес процесса 288 + база + хранилище, с четвертью сверху, не меньше 400
@pytest.mark.parametrize("size, want", [(0, 400), (10 * MB, 430), (20 * MB, 480), (40 * MB, 580), (300 * MB, 1880)])
def test_the_guest_ceiling_grows_with_the_base_but_not_below_the_old_one(size, want):
    assert rsvzone.guest_memory_mb(size) == want


@pytest.mark.parametrize("size", [0, 5 * MB, 30 * MB, 300 * MB, 3000 * MB])
def test_the_guest_ceiling_covers_its_whole_store_plus_the_process(size):
    """Хранилище — tmpfs без свопа: записанное туда гостем входит в MemoryMax его юнита
    и не вытесняется, поэтому процессу остаётся потолок за вычетом хранилища."""
    assert rsvzone.guest_memory_mb(size) - rsvzone.store_mb(size) >= rsvzone.GUEST_PROC_MB + -(-size // MB)


def _unit_mem(text: str) -> tuple[str, str]:
    lines = dict(ln.split("=", 1) for ln in text.splitlines() if "=" in ln and not ln.startswith("#"))
    return lines["MemoryMax"], lines["MemoryHigh"]


def test_the_guest_unit_takes_its_ceiling_from_the_open_process(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert _unit_mem(_unit_text(tmp_path / "a")) == ("400M", "320M"), "без значения — потолок без базы"
    assert _unit_mem(_unit_text(tmp_path / "b", GUEST_MEMORY_MB="696")) == ("696M", "556M")


@pytest.mark.parametrize("bad", ["много", "12", "-5", "160M", "160"])
def test_garbage_or_a_too_small_value_gives_the_old_ceiling(tmp_path, bad):
    assert _unit_mem(_unit_text(tmp_path, GUEST_MEMORY_MB=bad)) == ("400M", "320M"), bad


def test_take_passes_the_guest_ceiling_to_the_script(core_inproc):
    from tests.unit.test_rsvzone import take, zone_runs
    take(memory_mb=696)
    take()
    (first, second) = zone_runs(core_inproc)
    assert first.argv[1] == "--take" and first.env["GUEST_MEMORY_MB"] == "696"
    assert "GUEST_MEMORY_MB" not in second.env, "без значения — умолчание скрипта"


def test_the_sandbox_ceiling_is_taken_from_the_package_size(host):
    (config.DATA_DIR / "reserve" / "guest.pkg").unlink()
    host.svc._rsvopen_launch({})
    assert host.spawn.unit.launches[-1].props()["MemoryMax"] == ["192M"], "пакета нет — прежний потолок"
    with open(config.DATA_DIR / "reserve" / "guest.pkg", "wb") as f:
        f.truncate(100 * MB)
    host.svc._rsvopen_launch({})
    assert host.spawn.unit.launches[-1].props()["MemoryMax"] == ["528M"]


def test_a_package_over_64_mb_is_a_warning_on_the_reserve_card(services, rsv):
    rc.pair_row(services)
    services.rsv_put("rsv_pkg_in", {"gen": 7, "fp": "DUMMY-fp", "size": 64 * MB})
    assert "памяти" not in card_text(services.reserve_card_data()), "64 МБ ровно — ещё без строки"
    services.rsv_put("rsv_pkg_in", {"gen": 7, "fp": "DUMMY-fp", "size": 100 * MB})
    d = services.reserve_card_data()
    assert d["pkg_mem"] == {"size": "0,1 ГБ", "need": "1,38 ГБ"}, d["pkg_mem"]
    assert "└ ⚠️ данные для переезда «" in card_text(d) and "понадобится около 1,38 ГБ RAM" in card_text(d), card_text(d)
