"""Порт вебхука гостевого экземпляра и право его занять (install/reserve-zone-setup.sh:
zone_port_floor, --shell, --take, юнит гостя).

Гость слушает вебхук внутри зоны на порту из WEBHOOK_PORTS (443, 80, 88, 8443), а у
его юнита права на порт ниже 1024 нет (CapabilityBoundingSet без
CAP_NET_BIND_SERVICE). В новом сетевом пространстве порог привилегированных портов —
1024, и слушатель падал «bind … permission denied»: переезд срывался «резерв не взял
право отвечать». Право выдаётся наименьшим способом — порогом пространства зоны с
наименьшего порта вебхука, а не правом процесса, который принимает запросы из сети.

Цена ошибки: порог выше порта вебхука — тот же отказ слушателя; порог ниже 53 —
гость может занять порт резолвера пользователей основы в зоне; право у юнита —
любой привилегированный порт процессу, открытому в сеть.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from awgbot.domain.services.reserve import compat
from tests.conftest import fake_cmd
from tests.unit.test_reserve_zone_script import _unit_text

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "reserve-zone-setup.sh"
SYSCTL = "net.ipv4.ip_unprivileged_port_start"


def _src() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _func(src: str, name: str) -> str:
    start = src.index(f"{name}() {{")
    return src[start:src.index("\n}\n", start) + 3]


def _ports() -> list[int]:
    m = re.search(r'^WEBHOOK_PORTS="([0-9 ]+)"$', _src(), re.M)
    assert m, "в скрипте нет WEBHOOK_PORTS"
    return [int(p) for p in m.group(1).split()]


def _floor(tmp_path: Path, *, ip_fails: bool = False) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Функция zone_port_floor с подставным `ip` (журнал вызовов)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    log = tmp_path / "ip.log"
    fake_cmd(bin_ / "ip", f'echo "$*" >> "{log}"\n' + ("exit 1\n" if ip_fails else "exit 0\n"))
    m = re.search(r'^WEBHOOK_PORTS="[0-9 ]+"$', _src(), re.M)
    prog = ("set -euo pipefail\nZONE=awg-guest\n" + m.group(0) + "\n"
            "say() { printf '%s\\n' \"$*\"; }\nnsx() { ip netns exec \"$ZONE\" \"$@\"; }\n"
            + _func(_src(), "zone_port_floor") + "zone_port_floor\n")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_}:/usr/bin:/bin"})
    return r, (log.read_text().splitlines() if log.exists() else [])


def test_the_zone_threshold_is_the_lowest_webhook_port(tmp_path):
    r, calls = _floor(tmp_path)
    assert r.returncode == 0, r.stderr
    assert calls == [f"netns exec awg-guest sysctl -qw {SYSCTL}={min(_ports())}"], calls


def test_every_webhook_port_is_free_to_bind_and_the_resolver_port_is_not():
    """Согласованность выбора порта и права: каждый порт, который план может выбрать,
    не ниже порога; порт резолвера зоны (53) — ниже, он гостю без права закрыт."""
    floor = min(_ports())
    assert all(p >= floor for p in _ports())
    assert 53 < floor <= 1024


def test_the_refusal_names_the_same_ports_the_plan_chooses_from():
    src = Path(compat.__file__).read_text(encoding="utf-8")
    m = re.search(r"нет свободного порта для вебхука \(([0-9, ]+) заняты\)", src)
    assert m and [int(p) for p in m.group(1).split(", ")] == _ports()


def test_a_threshold_that_did_not_stick_is_a_warning_not_a_stop(tmp_path):
    """Ядро без порога в пространстве — строка ВНИМАНИЕ (её пишет core в журнал), режим идёт
    дальше: слушатель вебхука скажет свою причину сам."""
    r, _ = _floor(tmp_path, ip_fails=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ("ВНИМАНИЕ: порог привилегированных портов в зоне не выставлен — гостевой экземпляр "
                                "не сможет слушать вебхук на порту ниже 1024")


@pytest.mark.parametrize("mode", ["cmd_shell", "cmd_take"])
def test_the_shell_and_the_take_set_the_threshold_before_the_guest_starts(mode):
    """Оболочка ставит порог при создании пространства; --take — ещё раз до юнитов гостя:
    оболочка, поднятая прежним выпуском, его не ставила."""
    body = _func(_src(), mode)
    assert "zone_port_floor" in body, mode
    if mode == "cmd_take":
        assert body.index("zone_port_floor") < body.index("write_units"), "порог — после старта гостя"


def test_the_guest_unit_gets_no_right_to_bind_privileged_ports(tmp_path):
    """Выбор — порог пространства, а не право юнита: у процесса, принимающего запросы из
    сети, права занять любой привилегированный порт нет."""
    text = _unit_text(tmp_path)
    caps = [ln for ln in text.splitlines() if ln.startswith(("CapabilityBoundingSet=", "AmbientCapabilities="))]
    assert caps and all("CAP_NET_BIND_SERVICE" not in ln for ln in caps), caps
