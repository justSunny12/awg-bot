"""awg-bot.sh: файлы обвязки шлюза в снимке данных и при возврате на прежнюю версию
(prev_host_files и prev_host_apply в install/lib/prevetc.sh, iface_units_drop_extra и
iface_units_settle в install/lib/previfaces.sh, prev_data_put в install/lib/rollback.sh).

На шлюзе в перечень файлов настроек хоста входят каталог обвязки целиком (с локальными
настройками файервола — списком SSH-доступа шлюза) и файл юнита обвязки (её параметры —
строки Environment=). Вернулись другими — systemd перечитывает юниты до запуска юнитов
интерфейсов, а обвязка, работавшая по снимку, перевыставляется один раз (если её уже не
запустил возврат конфига линка); из запуска службы хоста — в очередь. Обвязку, которой на
момент снимка не было (юнит на месте, в снимке его нет), снимает целиком скрипт обвязки
возвращённой версии — до замены файлов.

Цена ошибки: прежний скрипт над строками юнита нового вида; шлюз, подключённый после
снимка, с линком и таблицами под базой, которая о нём не знает; два прогона обвязки
подряд; потерянные адреса SSH-доступа без единого слова. Скрипт настоящий целиком;
systemctl, awg-quick и скрипт обвязки прежнего кода — подставные с журналом вызовов.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat, host_path
from tests5.scripts.update.test_update_boot_iface_starting import GW, NEWLINK, _from_start, _Gw
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_prev_data import _files

pytestmark = pytest.mark.unit

FW = 'ADMIN_IPS_EXTRA="198.51.100.7"\n'
UNIT_TEXT = '[Service]\nEnvironment="AWG_LINK_IF=awglink"\n'


class _GwFiles(_Gw):
    """Шлюз с каталогом обвязки (итог прогона, список SSH-доступа, вложенный каталог) и файлом её
    юнита; у прежнего кода — подставной скрипт обвязки: пишет в журнал, были ли на месте её юнит,
    конфиг линка и каталог, и при успехе снимает юнит и каталог, как настоящий `--rollback`."""

    def __init__(self, tmp: Path):
        super().__init__(tmp)
        self.gwetc = Path(host_path(tmp, "GW_ETC_DIR"))
        self.unit_file = self.unit.parent / GW
        self.etc_put()
        u, c, e = self.unit_file, self.awg / "awglink.conf", self.gwetc
        _exe(self.inst / ".prev-code" / "install" / "routing-gw-setup.sh",
             f'#!/bin/sh\nu=no; [ -e "{u}" ] && u=yes\nc=no; [ -e "{c}" ] && c=yes\ne=no; [ -d "{e}" ] && e=yes\n'
             'echo "gw-setup $* unit=$u conf=$c etc=$e" >> "$CALLS"\n'
             '[ "${GW_SETUP_RC:-0}" = 0 ] || exit 1\n'
             f'rm -f "{u}"; rm -rf "{e}"\n')

    def etc_put(self, fw: str = FW, state: str = "DUMMY run result\n") -> None:
        (self.gwetc / "tx").mkdir(parents=True, exist_ok=True)
        (self.gwetc / "firewall.env").write_text(fw, encoding="utf-8")
        (self.gwetc / "last-run").write_text(state, encoding="utf-8")
        (self.gwetc / "tx" / "journal").write_text("DUMMY uplink journal\n", encoding="utf-8")

    def gw_files(self) -> dict:
        return {"etc": _files(self.gwetc) if self.gwetc.exists() else None,
                "unit": self.unit_file.read_bytes() if self.unit_file.exists() else None}

    def gw_runs(self) -> list[str]:
        return [c for c in self.did() if c.endswith(f"start {GW}") or c.endswith(f"restart {GW}")]


def _connected_later(tmp_path: Path, *, sealed: bool = False) -> _GwFiles:
    """Шлюз подключили после снимка: на момент снимка ни юнита обвязки, ни её каталога, ни конфига
    линка, ни одного работающего юнита интерфейса; после — всё на месте и работает. Возврат с таким
    шлюзом — только под сторожем (зафиксированный снимок источником не берётся: sealed — зафиксировать)."""
    host = _GwFiles(tmp_path)
    host.unit_file.unlink()
    shutil.rmtree(host.gwetc)
    (host.awg / "awglink.conf").unlink()
    (host.sd / "links" / "awglink").unlink()
    host.unit_set(GW, enabled=False, active=False)
    host.unit_set("awg-quick@awg0.service", enabled=False, active=False)
    host.updated() if sealed else host.post_update()
    host.unit_file.write_text(UNIT_TEXT, encoding="utf-8")
    host.etc_put()
    host.conf_put("awglink", NEWLINK)
    (host.sd / "links" / "awglink").write_text("", encoding="utf-8")
    host.unit_set(GW, enabled=True, active=True)
    return host


# ── перечень ─────────────────────────────────────────────────────────────────

def _list(tmp_path: Path, gateway: bool) -> list[str]:
    src = flat()
    start = src.index("prev_host_files() {")
    func = src[start:src.index("\n}\n", start) + 3]
    prog = "\n".join(["set -euo pipefail", 'GW_ETC_DIR=/G; UNIT_PATH=/U/awg-bot.service',
                      *(f"{n}=/{n}" for n in ("USERS_DNS_DIR", "ADMIN_DNS_DIR", "SYSCTL_D_DIR", "NFT_D_DIR")),
                      "USERS_DNS_UNIT=/S/awgbot-dns.service",
                      f"is_gateway_role() {{ return {0 if gateway else 1}; }}", func, "prev_host_files"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_the_gateway_lists_its_plumbing_and_the_server_list_is_as_before(tmp_path):
    assert _list(tmp_path, True) == ["awg-gw /G -", f"gw-unit /U {GW}", "gw-dns-unit /U awg-gw-dns.service"]
    assert _list(tmp_path, False) == ["users-dns /USERS_DNS_DIR -",
                                      "users-dns-unit /S awgbot-dns.service",
                                      "admin-dns /ADMIN_DNS_DIR -", "sysctl /SYSCTL_D_DIR 99-awg-bot.conf",
                                      "nft /NFT_D_DIR awg-bot-guard.nft"]


# ── снимок ───────────────────────────────────────────────────────────────────

def test_the_snapshot_of_a_gateway_takes_the_plumbing_dir_and_its_unit(tmp_path):
    host = _GwFiles(tmp_path)
    host.post_update()
    h = host.snap / "host"
    assert _files(h / "awg-gw") == _files(host.gwetc) and _files(h / "gw-unit") == {GW: UNIT_TEXT.encode()}
    meta = host.meta()
    assert meta["SHA"]["host/awg-gw/firewall.env"] == hashlib.sha256(FW.encode()).hexdigest()
    assert meta["SHA"][f"host/gw-unit/{GW}"] == hashlib.sha256(UNIT_TEXT.encode()).hexdigest()
    lines = (host.snap / "meta").read_text(encoding="utf-8").splitlines()
    assert [ln for ln in lines if ln.startswith("HOST=")] == ["HOST=awg-gw 1", "HOST=gw-unit 1", "HOST=gw-dns-unit 1"]


# ── возврат ──────────────────────────────────────────────────────────────────

def test_changed_plumbing_comes_back_byte_for_byte_and_is_reapplied_once_after_a_reload(tmp_path):
    host = _GwFiles(tmp_path)
    was = host.gw_files()
    host.updated()
    host.unit_file.write_text(UNIT_TEXT + 'Environment="AWG_GW_DUMMY=1"\n', encoding="utf-8")
    host.etc_put(state="DUMMY run result of the new version\n")
    (host.gwetc / "release").write_text("DUMMY new release mark\n", encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_files() == was
    did = host.did()
    assert host.gw_runs() == [f"systemctl restart {GW}"], did
    assert did.index("systemctl daemon-reload") < did.index(f"systemctl restart {GW}"), did
    assert "обвязка шлюза перевыставлена" in r.stdout
    assert "список адресов SSH-доступа шлюза" not in r.stderr, "firewall.env тот же — строки о нём нет"


def test_plumbing_started_by_the_link_config_return_is_not_started_again(tmp_path):
    host = _GwFiles(tmp_path)
    host.updated()
    host.rekeyed()
    host.unit_file.write_text(UNIT_TEXT + 'Environment="AWG_GW_DUMMY=1"\n', encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    did = host.did()
    assert host.gw_runs() == [f"systemctl start {GW}"], did
    assert did.index("systemctl daemon-reload") < did.index(f"systemctl start {GW}"), did


def test_from_the_start_of_the_host_service_the_reapply_is_queued_without_waiting(tmp_path):
    host = _GwFiles(tmp_path)
    host.post_update()
    host.unit_file.write_text(UNIT_TEXT + 'Environment="AWG_GW_DUMMY=1"\n', encoding="utf-8")
    _from_start(host, "guard")
    did = host.did()
    assert f"systemctl --no-block restart {GW}" in did and f"systemctl restart {GW}" not in did, did


def test_the_same_plumbing_leaves_its_unit_alone(tmp_path):
    host = _GwFiles(tmp_path)
    host.updated()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [], host.gw_calls()


@pytest.mark.parametrize("changed", [True, False])
def test_a_firewall_list_that_came_back_different_is_told(tmp_path, changed):
    host = _GwFiles(tmp_path)
    host.updated()
    host.etc_put(fw=FW.replace('"\n', ' 203.0.113.8"\n') if changed else FW, state="DUMMY newer run\n")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.gwetc / "firewall.env").read_text(encoding="utf-8") == FW
    assert ("список адресов SSH-доступа шлюза вернулся к виду на момент снимка" in r.stderr) is changed, r.stderr


def test_plumbing_connected_after_the_snapshot_is_removed_by_its_script_before_the_files_change(tmp_path):
    host = _connected_later(tmp_path)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    stop = log.index(f"systemctl stop {GW}")
    assert log[stop + 1] == "gw-setup --rollback unit=yes conf=yes etc=yes", log
    assert f"systemctl disable --now {GW}" not in log
    assert not host.unit_file.exists() and not host.gwetc.exists() and not (host.awg / "awglink.conf").exists()
    assert "шлюз подключён после снимка: обвязка снята целиком" in r.stdout


def test_a_failing_plumbing_script_is_told_and_the_unit_is_disabled_as_before(tmp_path):
    host = _connected_later(tmp_path)
    r = host.rollback(env={"GW_SETUP_RC": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert "gw-setup --rollback unit=yes conf=yes etc=yes" in log
    assert log.index("gw-setup --rollback unit=yes conf=yes etc=yes") < log.index(f"systemctl disable --now {GW}")
    assert "routing-gw-setup.sh --rollback" in r.stderr, r.stderr
    assert not host.unit_file.exists() and not host.gwetc.exists()


def test_a_unit_present_but_idle_at_the_snapshot_is_disabled_as_before(tmp_path):
    host = _GwFiles(tmp_path)
    host.unit_set(GW, enabled=False, active=False)
    host.updated()
    host.unit_set(GW, enabled=True, active=True)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert f"systemctl disable --now {GW}" in log and not [c for c in log if c.startswith("gw-setup")], log
    assert host.unit_file.read_text(encoding="utf-8") == UNIT_TEXT


@pytest.mark.parametrize("snapped", [False, True], ids=["no-dir-at-the-snapshot", "same-list-at-the-snapshot"])
def test_the_firewall_list_is_compared_before_the_plumbing_script_takes_it_away(tmp_path, snapped):
    """Скрипт обвязки, снимая шлюз, подключённый после снимка, уносит firewall.env: сравнение — до него.
    Каталога на момент снимка не было — список, заведённый после, потерян (одна строка); был тот же — ни строки."""
    host = _GwFiles(tmp_path)
    host.unit_file.unlink()
    host.unit_set(GW, enabled=False, active=False)
    if not snapped:
        shutil.rmtree(host.gwetc)
    host.post_update()                                     # шлюз после снимка: возврат — только под сторожем
    host.unit_file.write_text(UNIT_TEXT, encoding="utf-8")
    host.etc_put()
    host.unit_set(GW, enabled=True, active=True)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert any(c.startswith("gw-setup --rollback") for c in host.log())
    assert r.stderr.count("список адресов SSH-доступа шлюза вернулся к виду на момент снимка") == (0 if snapped else 1), \
        r.stderr


def test_plumbing_connected_after_the_snapshot_is_removed_even_when_the_awg_dir_of_the_snapshot_is_out_of_shape(tmp_path):
    host = _connected_later(tmp_path)
    meta = host.snap / "meta"
    meta.write_text("".join(("AWGDIR=relative/dir" if ln.startswith("AWGDIR=") else ln) + "\n"
                            for ln in meta.read_text(encoding="utf-8").splitlines()), encoding="utf-8")
    host.rollback()
    log = host.log()
    assert [c for c in log if c.startswith("gw-setup --rollback unit=yes")], log
    assert log.index(f"systemctl stop {GW}") < next(i for i, c in enumerate(log) if c.startswith("gw-setup"))
    assert not host.unit_file.exists()


def test_a_failed_start_of_the_plumbing_is_not_tried_again_by_the_reapply(tmp_path):
    """Обвязка по снимку работала, сейчас лежит, её юнит вернулся другим, запуск отказал: второго прогона
    (перевыставления) и второго предупреждения нет."""
    host = _GwFiles(tmp_path)
    host.updated()
    host.unit_set(GW, enabled=True, active=False)
    host.unit_file.write_text(UNIT_TEXT + 'Environment="AWG_GW_DUMMY=1"\n', encoding="utf-8")
    r = host.rollback(env={"GW_START_RC": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_runs() == [f"systemctl start {GW}"], host.did()
    assert sum(1 for ln in r.stderr.splitlines() if GW in ln) == 1, r.stderr


# ── обрыв после замены файлов хоста ─────────────────────────────────────────

_CUT = ('eval "$(declare -f prev_host_put | sed \'1s/^prev_host_put/_cut_host_put/\')"\n'
        'prev_host_put() { _cut_host_put; kill -9 $$; }\n')


def _cut_then_settle(host) -> subprocess.CompletedProcess:
    """Возврат убит сразу после замены файлов хоста; следующая команда доводит его по журналу."""
    hook = host.tmp / "hook.sh"
    was = hook.read_text(encoding="utf-8")
    hook.write_text(was + _CUT, encoding="utf-8")
    r = host.rollback()
    assert r.returncode == -9, r.stdout + r.stderr
    hook.write_text(was, encoding="utf-8")
    host.calls.write_text("", encoding="utf-8")
    r = host.settle()
    assert r.returncode == 0 and not (host.rootdir / "prev-return").exists(), r.stdout + r.stderr
    return r


def test_a_cut_after_the_plumbing_files_still_reloads_and_reapplies_in_the_settle(tmp_path):
    host = _GwFiles(tmp_path)
    was = host.gw_files()
    host.updated()
    host.unit_file.write_text(UNIT_TEXT + 'Environment="AWG_GW_DUMMY=1"\n', encoding="utf-8")
    _cut_then_settle(host)
    did = host.did()
    assert host.gw_files() == was
    # доводит запуск службы хоста: прогон обвязки — в очередь, не дожидаясь
    assert host.gw_runs() == [f"systemctl --no-block restart {GW}"], did
    assert did.index("systemctl daemon-reload") < did.index(f"systemctl --no-block restart {GW}"), did


def test_a_cut_after_the_resolver_unit_still_restarts_the_resolver_in_the_settle(tmp_path):
    from tests5.scripts.update.test_rollback_host_files import DNSMASQ, UNIT, _Host
    host = _Host(tmp_path).updated()
    host.live()
    host.put(host.dns_unit, UNIT + "RestartSec=1\n")
    _cut_then_settle(host)
    did = host.did()
    assert did.index("systemctl daemon-reload") < did.index(f"systemctl restart {DNSMASQ}"), did
    assert host.host_files() == host.host_before

