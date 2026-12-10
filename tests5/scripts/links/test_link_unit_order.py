"""
install/routing-link-setup.sh: юнит линка упорядочен с агентом сервера — `Before=` юнита агента. Остановка идёт
в порядке, обратном запуску: агент гасится раньше линков и закрывает сессии каналов со шлюзами, пока линки стоят.

Свойства: шаблон несёт строку порядка с именем юнита агента установщика (AGENT_UNIT_PATH) и конечный срок запуска
(агент ждёт конца запуска линков); шаблон — файл скрипта целиком: приём линка (--adopt) и режим --unit не трогают
шаблон, совпадающий с отрисованным, и переписывают отличающийся любой строкой (прежний выпуск, правка руками);
--unit перечитывает юниты, экземпляры линков не перезапускает и не включает; повтор и отсутствие шаблона — ничего.

Цена ошибки: при перезагрузке сервера линк снимается первым, конец сессии уходит в снятый интерфейс, и шлюз
держит мёртвую сессию до keepalive ядра — десятки минут без связи с сервером.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import SH, core_value
from tests5.scripts.links.test_link_script_adopt import Vps
from tests5.scripts.links.test_link_script_rekey import SCRIPT, VPS_LIVE

pytestmark = pytest.mark.unit

AGENT = Path(core_value("AGENT_UNIT_PATH")).name
BEFORE = f"Before={AGENT}"
# шаблон, каким его ставили выпуски до строки порядка: ExecStop уже через скрипт
OLD = ("[Unit]\nDescription=DUMMY\nAfter=network-online.target\nWants=network-online.target\n\n"
       "[Service]\nType=oneshot\nRemainAfterExit=yes\nEnvironment=LINK_IF=%i\n"
       "ExecStart=/usr/local/sbin/routing-link-setup.sh --reassert\n"
       "ExecStop=/usr/local/sbin/routing-link-setup.sh --down\n\n[Install]\nWantedBy=multi-user.target\n")


def _unit_mode(vps: Vps) -> subprocess.CompletedProcess:
    vps.log.write_text("", encoding="utf-8")
    env = {"PATH": f"{vps.bin}:/usr/bin:/bin", "UNIT_TEMPLATE": str(vps.unit)}
    return subprocess.run([SH, str(SCRIPT), "--unit"], capture_output=True, text=True, env=env, timeout=30)


def _unit_section(text: str) -> list[str]:
    return text.split("[Service]")[0].splitlines()


def _service_section(text: str) -> list[str]:
    return text.split("[Service]")[1].split("[Install]")[0].splitlines()


def _rendered(tmp_path: Path) -> str:
    """Шаблон, каким его пишет скрипт: приём линка на чистом каталоге."""
    ref = tmp_path / "ref"; ref.mkdir()
    vps = Vps(ref)
    (vps.conf_dir / "awglink2.conf").write_text(VPS_LIVE, encoding="utf-8")
    assert vps.run().returncode == 0
    return vps.unit.read_text(encoding="utf-8")


def test_the_template_orders_the_link_before_the_agent_unit_of_the_installer(tmp_path):
    vps = Vps(tmp_path)
    (vps.conf_dir / "awglink2.conf").write_text(VPS_LIVE, encoding="utf-8")
    assert vps.run().returncode == 0
    unit = vps.unit.read_text(encoding="utf-8")
    assert BEFORE in _unit_section(unit), unit
    assert AGENT == core_value("AGENT_SERVICE") + ".service", "юнит агента у установщика назван двумя именами"
    limits = [ln for ln in _service_section(unit) if ln.startswith("TimeoutStartSec=")]
    assert len(limits) == 1 and re.fullmatch(r"TimeoutStartSec=[1-9][0-9]*(min|s)", limits[0]), limits


def test_adopt_rewrites_a_template_of_the_former_form(tmp_path):
    vps = Vps(tmp_path)
    (vps.conf_dir / "awglink2.conf").write_text(VPS_LIVE, encoding="utf-8")
    vps.unit.write_text(OLD, encoding="utf-8")
    r = vps.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert BEFORE in _unit_section(vps.unit.read_text(encoding="utf-8"))
    assert "systemctl daemon-reload" in vps.calls()


def test_adopt_keeps_a_template_equal_to_the_rendered_one(tmp_path):
    vps = Vps(tmp_path)
    (vps.conf_dir / "awglink2.conf").write_text(VPS_LIVE, encoding="utf-8")
    want = _rendered(tmp_path)
    vps.unit.write_text(want, encoding="utf-8")
    r = vps.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert vps.unit.read_text(encoding="utf-8") == want
    assert "systemctl daemon-reload" not in vps.calls()


def _off_by_a_line(want: str, how: str) -> str:
    if how == "added":
        return want + "# DUMMY: правка руками\n"
    return "".join(ln for ln in want.splitlines(keepends=True) if not ln.startswith(how))


@pytest.mark.parametrize("how", ["added", "TimeoutStartSec=", "Description="])
def test_adopt_rewrites_a_template_differing_by_any_line(tmp_path, how):
    vps = Vps(tmp_path)
    (vps.conf_dir / "awglink2.conf").write_text(VPS_LIVE, encoding="utf-8")
    want = _rendered(tmp_path)
    vps.unit.write_text(_off_by_a_line(want, how), encoding="utf-8")
    r = vps.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert vps.unit.read_text(encoding="utf-8") == want
    assert "systemctl daemon-reload" in vps.calls()


def test_unit_mode_rewrites_a_template_without_only_the_start_limit(tmp_path):
    vps = Vps(tmp_path)
    want = _rendered(tmp_path)
    vps.unit.write_text(_off_by_a_line(want, "TimeoutStartSec="), encoding="utf-8")
    r = _unit_mode(vps)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "unit: rewritten", r.stdout + r.stderr
    assert vps.unit.read_text(encoding="utf-8") == want
    assert "systemctl daemon-reload" in vps.calls()


def test_unit_mode_rewrites_the_former_template_and_reloads_without_touching_the_links(tmp_path):
    vps = Vps(tmp_path)
    vps.unit.write_text(OLD, encoding="utf-8")
    r = _unit_mode(vps)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines()[-1] == "unit: rewritten"
    unit = vps.unit.read_text(encoding="utf-8")
    assert BEFORE in _unit_section(unit) and "--down" in unit and "--reassert" in unit
    c = vps.calls()
    assert "systemctl daemon-reload" in c, c
    assert not [x for x in c if x.startswith("systemctl ") and x != "systemctl daemon-reload"], c
    assert not [x for x in c if x.startswith(("awg-quick", "ip ", "awg "))], c


def test_unit_mode_again_changes_nothing(tmp_path):
    vps = Vps(tmp_path)
    vps.unit.write_text(OLD, encoding="utf-8")
    assert _unit_mode(vps).returncode == 0
    was = vps.unit.read_text(encoding="utf-8")
    r = _unit_mode(vps)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "unit: current", r.stdout + r.stderr
    assert vps.unit.read_text(encoding="utf-8") == was
    assert vps.calls() == []


def test_unit_mode_without_a_template_puts_none(tmp_path):
    vps = Vps(tmp_path)
    r = _unit_mode(vps)
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "unit: none", r.stdout + r.stderr
    assert not vps.unit.exists() and vps.calls() == []
