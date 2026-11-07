"""
Файл записей dnsmasq берётся копией: вшитый в routing-gw-setup.sh
`awg-lan-services.sh FILE` (записи SMB соседних сетей на шлюзе). Резолвер
администратора на сервере файла от вызывающего больше не берёт — его по
записям собирает и пишет core (tests/unit/test_core_dns_records.py).

Файл по названному пути читается ОДИН раз — во временную копию (`mktemp`):
проверяется белым списком и ставится она. Подмена файла по названному пути
после взятия копии (окно — проверка и сравнение) на
установленное не влияет; копия убирается при любом выходе — после установки,
после отказа проверки, после отказа dnsmasq.

Цена ошибки: между проверкой и `install` в файл по тому же пути успевают
дописать `server=/awg.internal/<чужой адрес>` или `address=/…/` — и резолвер
шлюза отдаёт имена чужому серверу, хотя белый список «проверил» файл.

Программы хоста подставные; подмена — в подставной программе, которую скрипт
зовёт строго после взятия копии и до установки (`cmp`).
"""
from __future__ import annotations

import subprocess

import pytest

from tests.conftest import SH, fake_cmd, fake_mktemp
from tests.unit import _gw_lan_common as _c
from tests.unit._gw_lan_common import _heredoc, _svc_file

pytestmark = pytest.mark.unit

EVIL = "server=/awg.internal/203.0.113.66\n"

script = _c.script


# ── шлюз: awg-lan-services.sh ────────────────────────────────────────────────
@pytest.fixture()
def svc(script, tmp_path):
    """awg-lan-services.sh из routing-gw-setup.sh во временном каталоге; `cmp`
    (зовётся после проверки белым списком и до установки) при SWAP подменяет
    файл по названному пути и дальше работает как настоящий."""
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    dns_d = tmp_path / "dnsmasq.d"; dns_d.mkdir()
    log = tmp_path / "log"; log.write_text("", encoding="utf-8")
    tmpdir = tmp_path / "tmpdir"; tmpdir.mkdir()
    fake_mktemp(bin_dir)
    fake_cmd(bin_dir / "systemctl", f'echo "systemctl $*" >> {log}; exit "${{RESTART_RC:-0}}"\n')
    fake_cmd(bin_dir / "dnsmasq", f'echo "dnsmasq $*" >> {log}; exit "${{DNSMASQ_TEST_RC:-0}}"\n')
    fake_cmd(bin_dir / "id", 'echo 0\n')
    src = tmp_path / "peer-services.conf.new"
    fake_cmd(bin_dir / "cmp", f'[ -z "${{SWAP:-}}" ] || printf "%s" "$SWAP" > "{src}"\n'
                              'PATH=/usr/bin:/bin exec cmp "$@"\n')
    tool = tmp_path / "awg-lan-services.sh"
    tool.write_text(_heredoc(script, "LAN_SERVICES", "SVCEOF"), encoding="utf-8"); tool.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "AWG_DNSMASQ_D": str(dns_d), "AWG_LAN_DUMP": str(tmp_path / "dump"),
           "TMPDIR": str(tmpdir)}

    def go(text: str, **over) -> subprocess.CompletedProcess:
        src.write_text(text, encoding="utf-8")
        return subprocess.run([SH, str(tool), str(src)], capture_output=True, text=True, env={**env, **over},
                              timeout=30)
    return type("S", (), {"go": staticmethod(go), "conf": dns_d / "awg-gw-peer-services.conf", "src": src,
                          "log": log, "copies": staticmethod(lambda: sorted(p.name for p in tmpdir.iterdir()))})


def test_services_swapped_after_the_copy_install_what_was_checked(svc):
    text = _svc_file()
    r = svc.go(text, SWAP=text + EVIL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert svc.src.read_text(encoding="utf-8") == text + EVIL, "сценарий не тот: подмены не было"
    assert svc.conf.read_text(encoding="utf-8") == text, "поставлен не проверенный текст"
    assert "server=" not in svc.conf.read_text(encoding="utf-8")


@pytest.mark.parametrize("case", ["installed", "whitelist", "dnsmasq-test", "restart", "same"])
def test_services_leave_no_copy_behind(svc, case):
    text = _svc_file()
    if case == "same":
        assert svc.go(text).returncode == 0
    body, over, rc = {
        "installed": (text, {}, 0),
        "whitelist": (text + EVIL, {}, 2),
        "dnsmasq-test": (text, {"DNSMASQ_TEST_RC": "1"}, 1),
        "restart": (text, {"RESTART_RC": "1"}, 1),
        "same": (text, {}, 0),
    }[case]
    r = svc.go(body, **over)
    assert r.returncode == rc, f"{case}: код {r.returncode}\n{r.stdout}{r.stderr}"
    assert svc.copies() == [], f"{case}: копия файла записей осталась: {svc.copies()}"
