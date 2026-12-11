"""Таблица защиты сервера при старте системы — своим юнитом (install/lib/guardboot.sh `guard_unit`, его зовёт
`install_unit` на сервере): текст юнита, включение, строка include в общем конфиге nftables, служба nftables
с автозагрузки по действию администратора; снятие юнита удалением установки и установщиком со сносом.

Прогоняются настоящие функции во временном каталоге, systemctl — журнал с подставными ответами.

Цена ошибки: юнит без условия на файл — отказ запуска на каждой загрузке до первой постановки; без
порядка «после nftables» — чужая служба стирает таблицу сразу после загрузки; без PartOf и
ReloadPropagatedFrom — перезапуск и `reload` службы nftables снимают защиту до такта службы хоста;
`disable --now` или `stop` у службы nftables — стёрты все правила хоста (docker, ufw, fail2ban) посреди
установки; отказ включения или подъёма юнита, не пойманный предупреждением, — оборванная под `set -e`
установка; строка include, убранная при чужих файлах каталога, — правила администратора не грузятся после
перезагрузки; оставленные пустые строки прежних выпусков — файл пакета навсегда правленый; ссылка,
заменённая файлом, — система управления конфигурацией пишет мимо; чужие строки общего файла, сдвинутые
хоть на байт, — правка чужого конфига.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_globals, flat, host_path, sh_func
from tests5.scripts._parts import CLI, _func, _Host, _post, _wipe
from tests5.scripts.update.test_core_unit_script import _Units

pytestmark = pytest.mark.unit

SRC = flat()
UNIT = "awg-bot-guard.service"
UNIT_REL = "/etc/systemd/system/" + UNIT
GUARD_FILE = "/etc/nftables.d/awg-bot-guard.nft"


class _Run:
    """`guard_unit text` и `guard_unit` (как в `install_unit`) под `set -euo pipefail`: `enabled` — ответ
    `systemctl is-enabled nftables.service` (None — службы нет: пусто и код 1), `disable_rc`, `enable_rc`,
    `start_rc` — коды `systemctl disable` службы и `enable`/`start` юнита, `nft_off` — прогон по действию
    администратора; `nft_files` — файлы в каталоге таблицы, `link` — общий конфиг ссылкой на файл в другом
    каталоге, `stubs` — строки оболочки перед прогоном; после функции — метка AFTER (прогон идёт дальше)."""

    def __init__(self, tmp: Path, *, nft_off: int = 0, enabled: str | None = "disabled", disable_rc: int = 0,
                 enable_rc: int = 0, start_rc: int = 0, conf: bytes | None = None, conf_mode: int = 0o644,
                 nft_files: tuple[str, ...] = (), link: bool = False, stubs: str = ""):
        self.tmp = tmp
        self.log = tmp / "systemctl.log"
        self.conf = Path(host_path(tmp, "NFT_MAIN_CONF"))
        self.nft_d = host_path(tmp, "NFT_D_DIR")
        self.unit = tmp / UNIT_REL.lstrip("/")
        self.target = tmp / "cm" / "nftables.conf"
        if conf is not None:
            self.conf.parent.mkdir(parents=True, exist_ok=True)
            real = self.target if link else self.conf
            real.parent.mkdir(parents=True, exist_ok=True)
            real.write_bytes(conf)
            real.chmod(conf_mode)
            if link:
                self.conf.symlink_to(self.target)
        for name in nft_files:
            Path(self.nft_d).mkdir(parents=True, exist_ok=True)
            (Path(self.nft_d) / name).write_text("table inet t {}\n", encoding="utf-8")
        answer = "" if enabled is None else f'echo {enabled}; [ "{enabled}" = enabled ]; return'
        stub = (f'systemctl() {{ echo "systemctl $*" >> "{self.log}"; case "$1" in '
                f'is-enabled) [ ! -e "{tmp}/nft-off" ] || {{ echo disabled; return 1; }}; {answer or "return 1"} ;; '
                f'disable) [ {disable_rc} -ne 0 ] || : > "{tmp}/nft-off"; return {disable_rc} ;; '
                f'enable) return {enable_rc} ;; start) return {start_rc} ;; esac; return 0; }}')
        prog = "\n".join([
            "set -euo pipefail", core_globals(tmp), stub,
            'log() { echo "LOG $*"; }; warn() { echo "WARN $*"; }', stubs,
            sh_func(SRC, "guard_unit"), sh_func(SRC, "guard_include_drop"),
            f"GUARD_NFT_OFF={nft_off}", "guard_unit text", "guard_unit", "echo AFTER"])
        self.run = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                                  env={"PATH": "/usr/bin:/bin"})
        assert self.run.returncode == 0 and "AFTER" in self.run.stdout, self.run.stdout + self.run.stderr

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def warns(self) -> list[str]:
        return [ln for ln in self.run.stdout.splitlines() if ln.startswith("WARN")]

    def logs(self) -> list[str]:
        return [ln for ln in self.run.stdout.splitlines() if ln.startswith("LOG")]

    def lines(self) -> list[str]:
        return self.unit.read_text(encoding="utf-8").splitlines()

    def values(self, key: str) -> list[str]:
        return [ln.split("=", 1)[1] for ln in self.lines() if ln.startswith(key + "=")]


# ── юнит ─────────────────────────────────────────────────────────────────────
def test_the_unit_loads_the_table_file_before_the_network_and_after_the_nftables_service(tmp_path):
    r = _Run(tmp_path)
    file = f"{r.nft_d}/awg-bot-guard.nft"
    head = "\n".join(r.lines()).split("[Service]", 1)[0].splitlines()
    assert f"ConditionPathExists={file}" in head, r.lines()
    assert "DefaultDependencies=no" in head
    assert "network-pre.target" in r.values("Before")[0].split()
    assert r.values("Wants") == ["network-pre.target"]
    assert r.values("After") == ["nftables.service"]
    assert r.values("PartOf") == ["nftables.service"]
    assert r.values("Type") == ["oneshot"] and r.values("RemainAfterExit") == ["yes"]
    exe, *args = r.values("ExecStart")[0].split()
    assert exe.endswith("/nft") and args == ["-f", file]
    assert r.values("ReloadPropagatedFrom") == ["nftables.service"], "reload службы nftables таблицу не вернёт"
    assert r.values("ExecReload") == r.values("ExecStart")
    # после `stop` службы nftables PartOf снял и юнит: без ссылки в её .wants её `start` оставлял бы хост
    # без таблицы до такта службы хоста
    assert r.values("WantedBy")[0].split() == ["sysinit.target", "nftables.service"]
    assert r.unit.stat().st_mode & 0o777 == 0o644


def test_an_enabled_unit_is_enabled_again_by_every_run(tmp_path):
    """Включение у включённого юнита доставляет ссылки переписанного текста: обновление, пропустившее его,
    оставило бы юнит без ссылки в .wants службы nftables. Заглушка отвечает «enabled» на любой `is-enabled`
    (и службы nftables тоже), так что проверяется именно отсутствие вопроса о нашем юните."""
    calls = _Run(tmp_path, enabled="enabled").calls()
    assert f"systemctl enable {UNIT}" in calls, calls
    assert not [c for c in calls if c.startswith("systemctl is-enabled") and UNIT in c], calls
    assert "install_unit" in [ln.strip() for ln in sh_func(SRC, "update_env_steps").splitlines()]


def test_the_unit_is_enabled_and_started(tmp_path):
    calls = _Run(tmp_path).calls()
    assert f"systemctl enable {UNIT}" in calls and f"systemctl start {UNIT}" in calls, calls
    assert calls.index(f"systemctl enable {UNIT}") < calls.index(f"systemctl start {UNIT}")


def test_the_unit_text_goes_before_the_single_systemd_reload_of_the_install(tmp_path):
    """Своего перечитывания systemd у юнита нет: текст пишется до общего у `install_unit`."""
    assert "systemctl daemon-reload" not in _Run(tmp_path).calls()
    u = _Units(tmp_path / "inst", SRC, role="server")
    assert u.run.returncode == 0, u.run.stderr
    assert u.calls().count("systemctl daemon-reload") == 1, u.calls()
    assert (tmp_path / "inst" / UNIT_REL.lstrip("/")).exists()


@pytest.mark.parametrize("verb", ["enable", "start"])
def test_a_refused_enable_or_start_of_the_unit_warns_and_the_run_goes_on(tmp_path, verb):
    r = _Run(tmp_path, **{f"{verb}_rc": 1})
    assert len(r.warns()) == 1, r.run.stdout
    assert f"systemctl start {UNIT}" in r.calls()


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_install_unit_puts_the_unit_on_the_server_only(tmp_path, role):
    u = _Units(tmp_path, SRC, role=role)
    assert u.run.returncode == 0, u.run.stderr
    assert (tmp_path / UNIT_REL.lstrip("/")).exists() == (role == "server")
    assert any(c == f"systemctl enable {UNIT}" for c in u.calls()) == (role == "server"), u.calls()


# ── служба nftables ──────────────────────────────────────────────────────────
def test_the_administrator_run_takes_the_nftables_service_off_autostart_without_stopping_it(tmp_path):
    r = _Run(tmp_path, nft_off=1, enabled="enabled")
    nft = [c for c in r.calls() if "nftables" in c]
    assert nft == ["systemctl is-enabled nftables.service", "systemctl disable nftables.service"], nft
    assert len(r.warns()) == 1, r.run.stdout


@pytest.mark.parametrize("enabled", ["disabled", "masked", "static", None])
def test_a_service_not_enabled_or_missing_is_left_silently(tmp_path, enabled):
    r = _Run(tmp_path, nft_off=1, enabled=enabled)
    assert not [c for c in r.calls() if c.startswith("systemctl disable")], r.calls()
    assert r.warns() == [], r.run.stdout


def test_a_failed_disable_warns_and_the_run_goes_on(tmp_path):
    r = _Run(tmp_path, nft_off=1, enabled="enabled", disable_rc=1)
    assert "systemctl disable nftables.service" in r.calls()
    assert len(r.warns()) == 1, r.run.stdout


def test_an_automatic_run_does_not_touch_the_nftables_service(tmp_path):
    """Обновление и восстановление (GUARD_NFT_OFF не поднят) службу не трогают — даже включённую."""
    r = _Run(tmp_path, nft_off=0, enabled="enabled")
    assert not [c for c in r.calls() if "nftables" in c], r.calls()


def test_only_the_first_install_from_the_terminal_raises_the_takeover():
    first = sh_func(SRC, "cmd_reconfigure")
    lines = [ln.strip() for ln in first.splitlines()]
    at = [i for i, ln in enumerate(lines) if ln.startswith("GUARD_NFT_OFF=1")]
    assert len(at) == 1 and lines[at[0] + 1] == "install_unit", "подъём — не прямо перед юнитами установки"
    assert "configure_topology_auto" in "\n".join(lines[at[0] - 6:at[0]]), "подъём — не на пути установки сервера"
    assert "GUARD_NFT_OFF" not in sh_func(SRC, "update_env_steps")
    assert "GUARD_NFT_OFF=0" in SRC.split("guard_unit() {", 1)[0], "умолчание — не трогать"


# ── строка include ───────────────────────────────────────────────────────────
def _conf(nft_d: str, *, tail: str) -> tuple[bytes, bytes]:
    """Общий конфиг с нашей строкой (и её же с пробелами) и чужими: (до, ожидаемое после)."""
    keep = ["#!/usr/sbin/nft -f", "flush ruleset", "", "table inet mine {  ", "\tchain c { }", "}",
            'include "/etc/other.d/*.nft"', f'include "{nft_d}/mine.nft"']
    ours = [f'include "{nft_d}/*.nft"', f'  \tinclude "{nft_d}/*.nft"  ']
    before = "\n".join([keep[0], keep[1], ours[0], *keep[2:5], ours[1], *keep[5:]]) + tail
    after = "\n".join(keep) + tail
    return before.encode(), after.encode()


@pytest.mark.parametrize("tail", ["\n", ""], ids=["newline", "no-final-newline"])
def test_the_include_line_goes_and_every_other_byte_stays(tmp_path, tail):
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    before, after = _conf(nft_d, tail=tail)
    r = _Run(tmp_path, conf=before, conf_mode=0o640)
    assert r.conf.read_bytes() == after
    assert r.conf.stat().st_mode & 0o777 == 0o640, "режим общего файла сменился"
    assert [p.name for p in r.conf.parent.iterdir()] == ["nftables.conf"], "временная копия осталась"


def test_a_config_without_our_line_is_not_rewritten(tmp_path):
    text = b'#!/usr/sbin/nft -f\nflush ruleset\ninclude "/etc/other.d/*.nft"\n'
    conf = Path(host_path(tmp_path, "NFT_MAIN_CONF"))
    conf.parent.mkdir(parents=True)
    conf.write_bytes(text)
    ino = os.stat(conf).st_ino
    r = _Run(tmp_path)
    assert r.conf.read_bytes() == text and os.stat(r.conf).st_ino == ino


def test_no_config_no_file(tmp_path):
    r = _Run(tmp_path)
    assert not r.conf.exists() and not r.conf.parent.exists()


@pytest.mark.parametrize("fails", ["cp", "mv"])
def test_a_failed_copy_or_rename_keeps_the_config_and_warns(tmp_path, fails):
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    before, _ = _conf(nft_d, tail="\n")
    r = _Run(tmp_path, conf=before, stubs=f"{fails}() {{ return 1; }}")
    assert r.conf.read_bytes() == before
    assert [p.name for p in r.conf.parent.iterdir()] == ["nftables.conf"], "временная копия осталась"
    assert len(r.warns()) == 1, r.run.stdout


PKG = "#!/usr/sbin/nft -f\n\nflush ruleset\n\ntable inet filter {\n\tchain input {\n\t}\n}\n"


def _ours(nft_d: str) -> str:
    return f'include "{nft_d}/*.nft"'


@pytest.mark.parametrize("ours_file", [False, True], ids=["empty-dir", "only-our-table"])
def test_the_line_goes_when_the_folder_holds_no_foreign_files(tmp_path, ours_file):
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    r = _Run(tmp_path, conf=f"{PKG}\n{_ours(nft_d)}\n".encode(),
             nft_files=("awg-bot-guard.nft",) if ours_file else ())
    assert r.conf.read_bytes() == PKG.encode() and r.warns() == [], r.run.stdout


def test_foreign_files_in_the_folder_keep_the_line_and_are_named(tmp_path):
    """Строку грузят и чужие файлы каталога: она остаётся байт в байт, предупреждение называет их."""
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    before = f"{PKG}\n{_ours(nft_d)}\n".encode()
    r = _Run(tmp_path, conf=before, nft_files=("awg-bot-guard.nft", "50-admin.nft", "notes.txt"))
    assert r.conf.read_bytes() == before
    [warn] = r.warns()
    assert "50-admin.nft" in warn and "awg-bot-guard.nft" not in warn and "notes.txt" not in warn, warn


@pytest.mark.parametrize("blanks", [1, 4])
def test_blank_lines_written_before_the_appended_line_go_with_it(tmp_path, blanks):
    """Прежние выпуски дописывали в конец пустую строку и строку include; снятие убирало одну строку
    include, и пустые строки копились — файл пакета снова пакетный."""
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    r = _Run(tmp_path, conf=(PKG + "\n" * blanks + _ours(nft_d) + "\n").encode())
    assert r.conf.read_bytes() == PKG.encode()


def test_blank_lines_before_a_line_in_the_middle_stay(tmp_path):
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    r = _Run(tmp_path, conf=f"{PKG}\n{_ours(nft_d)}\ntable inet mine {{\n}}\n\n".encode())
    assert r.conf.read_bytes() == f"{PKG}\ntable inet mine {{\n}}\n\n".encode()


@pytest.mark.parametrize("enabled,nft_off", [("disabled", 0), (None, 0), ("enabled", 1)],
                         ids=["service-off", "no-service", "taken-off-first"])
def test_a_config_made_from_scratch_by_earlier_releases_goes_whole(tmp_path, enabled, nft_off):
    """Служба не включена (или её только что сняли с автозагрузки — снятие идёт до уборки) — файла нет."""
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    r = _Run(tmp_path, conf=f"#!/usr/sbin/nft -f\n\n{_ours(nft_d)}\n".encode(), enabled=enabled, nft_off=nft_off)
    assert not r.conf.exists(), r.run.stdout
    assert len(r.warns()) == nft_off, r.run.stdout


def test_a_config_from_scratch_keeps_its_head_while_the_service_is_enabled(tmp_path):
    """Включённая служба без файла падала бы при старте системы: остаётся голова."""
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    r = _Run(tmp_path, conf=f"#!/usr/sbin/nft -f\n\n{_ours(nft_d)}\n".encode(), enabled="enabled")
    assert r.conf.read_bytes() == b"#!/usr/sbin/nft -f\n" and r.warns() == [], r.run.stdout


def test_a_head_with_rules_after_it_stays(tmp_path):
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    r = _Run(tmp_path, conf=f"#!/usr/sbin/nft -f\nflush ruleset\n\n{_ours(nft_d)}\n".encode())
    assert r.conf.read_bytes() == b"#!/usr/sbin/nft -f\nflush ruleset\n"


def test_a_linked_config_is_edited_at_its_target_and_stays_a_link(tmp_path):
    nft_d = host_path(tmp_path, "NFT_D_DIR")
    r = _Run(tmp_path, conf=f"{PKG}\n{_ours(nft_d)}\n".encode(), link=True, conf_mode=0o600)
    assert r.conf.is_symlink() and r.conf.resolve() == r.target.resolve()
    assert r.target.read_bytes() == PKG.encode()
    assert r.target.stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in r.target.parent.iterdir()) == ["nftables.conf"], "временная копия осталась"


def test_the_package_checksum_only_changes_the_line_said(tmp_path):
    """Совпадение с суммой пакета меняет только строку журнала, не правку."""
    pkg = 'dpkg-query() {{ printf " %s {sum}\\n" "$NFT_MAIN_CONF"; }}'
    sums = 'md5sum() { echo "0123abcd  -"; }'

    def run(name: str, sum_: str) -> _Run:
        tmp = tmp_path / name
        before = f"{PKG}\n{_ours(host_path(tmp, 'NFT_D_DIR'))}\n".encode()
        return _Run(tmp, conf=before, stubs=sums + "\n" + pkg.format(sum=sum_))
    same, other = run("same", "0123abcd"), run("other", "ffff0000")
    assert same.conf.read_bytes() == other.conf.read_bytes() == PKG.encode()
    assert len(same.logs()) == len(other.logs()) == 1 and same.logs() != other.logs(), (same.logs(), other.logs())


# ── снятие ───────────────────────────────────────────────────────────────────
class _Yes(_Host):
    def stubs(self) -> str:
        return super().stubs() + "\nconfirm() { return 0; }"


def _unit_gone(h: _Host) -> bool:
    calls = h.calls()
    return f"systemctl disable --now {UNIT}" in calls and any(c.startswith("rm -f") and UNIT_REL in c for c in calls)


@pytest.mark.parametrize("table", [True, False], ids=["table-removed", "no-table"])
def test_uninstall_removes_the_unit_with_the_table(tmp_path, table):
    h = _Yes(tmp_path)
    h.put(UNIT_REL, "[Unit]\n")
    if table:
        h.put(GUARD_FILE, "table inet awg_bot_guard {}\n")
    r = _post(h, zone=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _unit_gone(h), h.calls()


def test_uninstall_keeps_the_unit_when_the_table_is_kept(tmp_path):
    """Таблицу оставили — её загрузчик остаётся: иначе оставленная таблица не пережила бы перезагрузку."""
    h = _Host(tmp_path)
    h.put(UNIT_REL, "[Unit]\n")
    h.put(GUARD_FILE, "table inet awg_bot_guard {}\n")
    r = _post(h, zone=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in h.calls() if UNIT in c], h.calls()


def test_uninstall_names_the_unit_by_its_global():
    assert '"$GUARD_UNIT_PATH"' in _func(CLI, "cmd_post_uninstall")


def test_the_wiping_installer_removes_the_unit(tmp_path):
    h = _Host(tmp_path)
    r = _wipe(h)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _unit_gone(h), h.calls()
