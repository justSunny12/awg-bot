"""Подъём зоны без оболочки и уборка за собой (install/reserve-zone-setup.sh).

- `--take` без оболочки зоны ставит её сам шагом `--shell` и идёт дальше: оболочку
  бот резерва ставит, только пока есть стороны линков шлюзов основы, — у пары без
  шлюзов её нет, и переезд отказывал «сначала --shell». Стороны линков — какие есть
  в каталоге: есть — поднимаются до клона, нет — без них. Оболочка есть — второй
  раз не ставится. Оболочка не встала — отказ до клона;
- `--teardown` и `--wipe` сбрасывают отказ своих юнитов в systemd (по именам юнитов
  зоны, чужих — нет): отказавший разовый перезапуск резолвера по спискам гостя иначе
  остаётся «failed» и после стирания, хост числится degraded;
- `--teardown` останавливает экземпляр журнала гостя, если гость не работает;
  `--wipe` его не трогает; `--relay` — как прежде.

Режимы гоняются bash'ем по функциям самого скрипта (обвязка `_Zone` из
test_reserve_zone_review), `ip`, `awg`, `nft`, `systemctl` — подставные в PATH.

Цена ошибки: переезд кнопкой или по аварийному коду у пары без шлюзов основы не
состоится никогда — пользователи основы без сервера; оболочка, поднятая после
клона, — сторона линка шлюза без пути к Telegram; сброс чужого юнита — уборка
стирает чужой отказ, который ждёт администратор хоста; журнал, снятый у живого
гостя, — его строки теряются.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import fake_cmd
from tests.unit.test_reserve_zone_review import LINK, _take
from tests.unit.test_reserve_zone_review import _Zone as _ReviewZone

pytestmark = pytest.mark.unit

ZONE_UNITS = ("awg-bot-guest-dns-reload.service", "awg-bot-guest-dns-reload.path", "awg-bot-guest-dns.service",
              "awg-bot-guest.service")


class _Zone(_ReviewZone):
    """Зона без оболочки: `ip netns add` создаёт файл пространства (NETNS_RC — код отказа);
    `systemctl is-active` отвечает по GUEST_ACTIVE (1 — гость работает)."""

    def __init__(self, tmp: Path):
        super().__init__(tmp)
        self.ns.unlink()
        fake_cmd(self.bin / "ip",
                 f'echo "ip $*" >> {self.log}\n'
                 f'if [ "$1 $2" = "netns add" ]; then [ "${{NETNS_RC:-0}}" = 0 ] || exit 1; : > {self.ns}; exit 0; fi\n'
                 'if [ "$1 $2" = "netns exec" ]; then shift 3; exec "$@"; fi\n'
                 'if [ "$1 $2" = "link show" ]; then exit 1; fi\n'
                 'if [ "$1 $2" = "rule del" ]; then exit 1; fi\n'
                 'exit 0\n')
        fake_cmd(self.bin / "systemctl",
                 f'echo "systemctl $*" >> {self.log}\n'
                 'if [ "$1" = is-active ]; then if [ "${GUEST_ACTIVE:-0}" = 1 ]; then\n'
                 '  [ "$2" = --quiet ] || echo active; exit 0; fi; [ "$2" = --quiet ] || echo inactive; exit 3; fi\n'
                 'exit 0\n')

    def order(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def mode(self, func: str, **env: str):
        """Режим снятия: файлы юнитов зоны — во временном каталоге (имена — прежние)."""
        u = self.tmp / "units"
        u.mkdir(exist_ok=True)
        paths = (f'UNIT="{u}/awg-bot-guest.service"; DNS_UNIT="{u}/awg-bot-guest-dns.service"; '
                 f'DNS_PATH_UNIT="{u}/awg-bot-guest-dns-reload.path"; DNS_RELOAD_UNIT="{u}/awg-bot-guest-dns-reload.service"')
        return self.run(f"{paths}\n{func}", **env)


@pytest.fixture()
def zone(tmp_path):
    return _Zone(tmp_path)


def _first(calls: list[str], prefix: str) -> int:
    return next(i for i, c in enumerate(calls) if c.startswith(prefix))


# ── --take без оболочки ─────────────────────────────────────────────────────

def test_take_without_the_shell_and_without_link_sides_puts_the_shell_itself(zone):
    zone.links.mkdir()
    r = _take(zone)
    assert r.returncode == 0 and "take: ok" in r.stdout, r.stdout + r.stderr
    calls = zone.order()
    assert _first(calls, "ip netns add awgtst-none") < _first(calls, "ip link add awgc"), \
        "клон поднят раньше оболочки"
    assert [c for c in calls if c.startswith("awg setconf")] and \
        all(".setconf" in c and "/awg/" in c for c in calls if c.startswith("awg setconf")), \
        "без сторон линков setconf — только у клона"
    assert zone.state().get("zone") == "present" and zone.state().get("phase") == "taking"


def test_take_without_the_shell_raises_the_link_sides_before_the_clone(zone):
    zone.links.mkdir()
    (zone.links / "awglink1.conf").write_text(LINK, encoding="utf-8")
    r = _take(zone)
    assert r.returncode == 0 and "take: ok" in r.stdout, r.stdout + r.stderr
    calls = zone.order()
    side = _first(calls, "awg setconf awgz")
    assert _first(calls, "ip netns add awgtst-none") < side < _first(calls, "ip link add awgc"), calls
    assert "ip link set awgz" in " ".join(calls) and any(c.endswith("name awglink1") for c in calls), \
        "сторона линка не перенесена в зону под своим именем"


def test_take_with_the_shell_in_place_does_not_put_it_again(zone):
    zone.ns.write_text("")
    zone.links.mkdir()
    r = _take(zone)
    assert r.returncode == 0 and "take: ok" in r.stdout, r.stdout + r.stderr
    assert not [c for c in zone.order() if c.startswith("ip netns add")], "оболочка поставлена второй раз"


def test_take_refuses_before_the_clone_when_the_shell_does_not_come_up(zone):
    zone.links.mkdir()
    r = _take(zone, NETNS_RC="1")
    assert r.returncode != 0 and "take: ok" not in r.stdout, r.stdout
    calls = zone.order()
    assert not [c for c in calls if c.startswith("ip link add awgc")], "клон поднят без зоны"
    assert not [c for c in calls if c.startswith("systemctl restart")], "гость запущен без зоны"
    assert zone.state().get("phase") != "taking"


def test_take_checks_the_form_of_its_values_before_it_puts_the_shell(zone):
    zone.links.mkdir()
    (zone.run_dir / "awg").mkdir(parents=True, exist_ok=True)
    r = zone.run("cmd_take", stdin="", GUEST_IF="awg0", GUEST_ADDR="bad")
    assert r.returncode != 0
    assert not [c for c in zone.order() if c.startswith("ip netns add")], "оболочка поставлена при значениях не по форме"


# ── уборка: отказ юнитов зоны и журнал гостя ────────────────────────────────

def _resets(zone: _Zone) -> list[str]:
    return [c.split()[-1] for c in zone.order() if c.startswith("systemctl reset-failed")]


def _journal_stops(zone: _Zone) -> list[str]:
    return [c for c in zone.order() if c.startswith("systemctl stop") and "journald" in c]


@pytest.mark.parametrize("func", ["cmd_teardown", "cmd_wipe"])
def test_teardown_and_wipe_reset_the_failure_of_the_zone_units_only(zone, func):
    zone.ns.write_text("")
    zone.put_state(phase="serving", iface="awg0", ifaces="awg0")
    r = zone.mode(func)
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(_resets(zone)) == sorted(ZONE_UNITS), zone.order()


def test_wipe_resets_the_units_after_their_files_are_gone(zone):
    """Юнит, отказавший до стирания, остаётся в systemd «failed» и без файла: сброс —
    после удаления файлов и перечитки, иначе systemd поднимал бы его запись заново."""
    zone.ns.write_text("")
    zone.put_state(phase="serving", iface="awg0", ifaces="awg0")
    assert zone.mode("cmd_wipe").returncode == 0
    calls = zone.order()
    assert _first(calls, "systemctl daemon-reload") < _first(calls, "systemctl reset-failed"), calls


def test_teardown_stops_the_guest_journal_when_the_guest_is_down(zone):
    zone.ns.write_text("")
    zone.put_state(phase="serving", iface="awg0", ifaces="awg0")
    assert zone.mode("cmd_teardown").returncode == 0
    stops = _journal_stops(zone)
    assert len(stops) == 1, zone.order()
    for unit in ("systemd-journald@awgtst-none.socket", "systemd-journald-varlink@awgtst-none.socket",
                 "systemd-journald@awgtst-none.service"):
        assert unit in stops[0].split(), stops
    calls = zone.order()
    assert _first(calls, "systemctl stop awg-bot-guest.service") < _first(calls, "systemctl stop systemd-journald"), \
        "журнал снят раньше гостя"


def test_teardown_keeps_the_journal_of_a_guest_that_did_not_stop(zone):
    zone.ns.write_text("")
    zone.put_state(phase="serving", iface="awg0", ifaces="awg0")
    assert zone.mode("cmd_teardown", GUEST_ACTIVE="1").returncode == 0
    assert not _journal_stops(zone), zone.order()


@pytest.mark.parametrize("func", ["cmd_wipe", "cmd_relay"])
def test_wipe_and_relay_leave_the_guest_journal(zone, func):
    zone.ns.write_text("")
    zone.put_state(phase="serving", iface="awg0", ifaces="awg0")
    assert zone.mode(func, RELAY_TO="203.0.113.5:45877").returncode == 0
    assert not _journal_stops(zone), zone.order()


def test_relay_resets_nothing(zone):
    zone.ns.write_text("")
    zone.put_state(phase="serving", iface="awg0", ifaces="awg0")
    assert zone.mode("cmd_relay", RELAY_TO="203.0.113.5:45877").returncode == 0
    assert not _resets(zone), zone.order()
