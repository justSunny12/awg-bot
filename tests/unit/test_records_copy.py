"""
Файл записей dnsmasq берётся копией: `awg-admin-dns-setup.sh records FILE`
(резолвер администратора на сервере) и вшитый в routing-gw-setup.sh
`awg-lan-services.sh FILE` (записи SMB соседних сетей на шлюзе).

Файл по названному пути читается ОДИН раз — во временную копию (`mktemp`):
проверяется белым списком и ставится она. Подмена файла по названному пути
после взятия копии (окно — ожидание замка до минуты, проверка, сравнение) на
установленное не влияет; копия убирается при любом выходе — после установки,
после отказа проверки, после отказа dnsmasq.

Цена ошибки: между проверкой и `install` в файл по тому же пути успевают
дописать `server=/awg.internal/<чужой адрес>` или `address=/…/` — и резолвер,
единственный DNS устройств администратора (или шлюза), отдаёт имена чужому
серверу, хотя белый список «проверил» файл.

Программы хоста подставные; подмена — в подставной программе, которую скрипт
зовёт строго после взятия копии и до установки (`flock` — у резолвера
администратора, `cmp` — у шлюза).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.conftest import SH, fake_cmd, fake_mktemp
from tests.unit import _gw_lan_common as _c
from tests.unit._gw_lan_common import _heredoc, _svc_file

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ADMIN = ROOT / "install" / "awg-admin-dns-setup.sh"
EVIL = "server=/awg.internal/203.0.113.66\n"

script = _c.script


# ── резолвер администратора: records ─────────────────────────────────────────
REC = ("# awg-bot (сервер AWG): SMB локальных сетей шлюзов для устройств админа.\n"
       "local=/awg.internal/\nhost-record=naspi5.awg.internal,192.168.1.10\n")


class _Admin:
    """Подставной хост резолвера администратора: журнал вызовов, своё TMPDIR
    (там должна появиться и исчезнуть копия), `flock`, который при SWAP
    подменяет файл по названному пути."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.bin = tmp / "bin"; self.bin.mkdir()
        self.journal = tmp / "journal"
        self.tmpdir = tmp / "tmpdir"; self.tmpdir.mkdir()
        fake_mktemp(self.bin)
        fake_cmd(self.bin / "systemctl", 'echo "systemctl $*" >> "$JOURNAL"\n'
                                         'case "$1" in is-active) exit 0 ;; restart) exit "${RESTART_RC:-0}" ;; esac\n')
        fake_cmd(self.bin / "dnsmasq", 'echo "dnsmasq $*" >> "$JOURNAL"; exit "${DNSMASQ_RC:-0}"\n')
        fake_cmd(self.bin / "ip", 'echo "ip $*" >> "$JOURNAL"\n')
        fake_cmd(self.bin / "flock", 'echo "flock $*" >> "$JOURNAL"\n'
                                     '[ -z "${SWAP:-}" ] || printf "%s" "$SWAP" > "$SRC_PATH"\n')
        self.admin_dir = tmp / "etc-admin-dns"
        self.records = self.admin_dir / "records.d" / "awg-smb.conf"
        self.src = tmp / "rec.conf"
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "JOURNAL": str(self.journal), "TMPDIR": str(self.tmpdir),
                    "ADMIN_DIR": str(self.admin_dir), "UNIT_FILE": str(tmp / "unit.service"),
                    "LOCK": str(tmp / "admin-dns.lock"), "EUID": "0", "SRC_PATH": str(self.src)}

    def run(self, *args, **over) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(ADMIN), *args], capture_output=True, text=True,
                              env={**self.env, **over}, timeout=30)

    def install(self) -> None:
        r = self.run("install", "10.9.1.1")
        assert r.returncode == 0, r.stdout + r.stderr

    def put(self, text: str, **over) -> subprocess.CompletedProcess:
        self.src.write_text(text, encoding="utf-8")
        return self.run("records", str(self.src), **over)

    def copies(self) -> list[str]:
        return sorted(p.name for p in self.tmpdir.iterdir())


@pytest.fixture()
def admin(tmp_path):
    a = _Admin(tmp_path)
    a.install()
    return a


def test_admin_records_swapped_after_the_copy_install_what_was_checked(admin):
    """Пока прогон ждал замок, по названному пути положили файл с `server=`:
    ставится проверенная копия, чужой строки в записях нет."""
    r = admin.put(REC, SWAP=REC + EVIL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "flock" in admin.journal.read_text(encoding="utf-8"), "сценарий не тот: замок не брался"
    assert admin.src.read_text(encoding="utf-8") == REC + EVIL, "сценарий не тот: подмены не было"
    assert admin.records.read_text(encoding="utf-8") == REC, "поставлен не проверенный текст"


def test_admin_records_a_swap_to_the_same_text_is_still_no_change(admin):
    """Повтор с теми же записями и подменой после копии: «записи не
    изменились», без рестарта — сравнение идёт с копией."""
    assert admin.put(REC).returncode == 0
    admin.journal.write_text("", encoding="utf-8")
    r = admin.put(REC, SWAP=REC + EVIL)
    assert r.returncode == 0 and "записи не изменились" in r.stdout + r.stderr, r.stdout + r.stderr
    assert "systemctl restart" not in admin.journal.read_text(encoding="utf-8")
    assert admin.records.read_text(encoding="utf-8") == REC


@pytest.mark.parametrize("case", ["installed", "whitelist", "dnsmasq-test", "restart"])
def test_admin_records_leave_no_copy_behind(admin, case):
    text, over, rc = {
        "installed": (REC, {}, 0),
        "whitelist": (REC + EVIL, {}, 2),
        "dnsmasq-test": (REC, {"DNSMASQ_RC": "1"}, 1),
        "restart": (REC, {"RESTART_RC": "1"}, 1),
    }[case]
    r = admin.put(text, **over)
    assert r.returncode == rc, f"{case}: код {r.returncode}\n{r.stdout}{r.stderr}"
    assert admin.copies() == [], f"{case}: копия файла записей осталась: {admin.copies()}"


def test_admin_records_dash_takes_no_copy(admin):
    assert admin.put(REC).returncode == 0
    r = admin.run("records", "-")
    assert r.returncode == 0 and not admin.records.exists(), r.stdout + r.stderr
    assert admin.copies() == []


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
