"""Таблица защиты шлюза при старте системы — своим юнитом (install/lib/guardboot.sh `gw_guard_unit`, его зовёт
`install_unit` на шлюзе): текст юнита, включение без подъёма, снятие с обвязкой, копия рядом с прежним кодом
и откат; ожидание таблицы защиты в конце установки сервера (`guard_wait` из `server_tail`).

Прогоняются настоящие функции во временном каталоге, systemctl и nft — журналы с подставными ответами.

Цена ошибки: юнит не ставится или стоит после network-pre — от подъёма сети до прогона юнита обвязки шлюз
открыт пользователям туннеля (до двух секунд на каждой загрузке); без условия на файл — отказ запуска на каждой
загрузке шлюза без обвязки; путь файла не тот, что пишет скрипт обвязки, — юнит тихо пропускается всегда;
подъём юнита установкой — наборы таблицы откатываются к прошлому прогону обвязки; юнит, переживший снятие или
откат на версию без него, — грузит файл, о котором снятие той версии не знает; ожидание таблицы без потолка —
установка висит; провал установки по сроку — хост с доведённой установкой считается неустановленным.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_globals, core_value, flat, host_path, sh_func
from tests5.scripts._parts import CLI, _func, _Host, _wipe
from tests5.scripts.install.test_uninstall_units import _post
from tests5.scripts.update.test_core_unit_script import _Units

pytestmark = pytest.mark.unit

SRC = flat()
ROOT = Path(__file__).resolve().parents[3]
UNIT = "awg-gw-guard.service"
UNIT_DIR = "/etc/systemd/system/"


def _bash(prog: str, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=timeout,
                          env={"PATH": "/usr/bin:/bin"})


class _Run:
    """`gw_guard_unit text` и `gw_guard_unit` (как в `install_unit`) под `set -euo pipefail`; `enable_rc` — код
    `systemctl enable`; после функции — метка AFTER (прогон идёт дальше)."""

    def __init__(self, tmp: Path, *, enable_rc: int = 0, nft: bool = True):
        self.log = tmp / "calls.log"
        self.unit = tmp / core_value("GW_GUARD_UNIT_PATH").lstrip("/")
        self.file = f"{host_path(tmp, 'GW_ETC_DIR')}/guard.nft"
        # nft юнита — подставной файл: есть (исполняемый) или нет
        self.nft = tmp / "sbin" / "nft"
        if nft:
            self.nft.parent.mkdir(parents=True, exist_ok=True)
            self.nft.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            self.nft.chmod(0o755)
        stub = (f'systemctl() {{ echo "systemctl $*" >> "{self.log}"; [ "$1" != enable ] || return {enable_rc}; }}; '
                f'nft() {{ echo "nft $*" >> "{self.log}"; }}')
        prog = "\n".join(["set -euo pipefail", core_globals(tmp), f'NFT_SBIN="{self.nft}"', stub,
                          'log() { echo "LOG $*"; }; warn() { echo "WARN $*"; }',
                          sh_func(SRC, "gw_guard_unit"), "gw_guard_unit text", "gw_guard_unit", "echo AFTER"])
        self.run = _bash(prog)
        assert self.run.returncode == 0 and "AFTER" in self.run.stdout, self.run.stdout + self.run.stderr

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def warns(self) -> list[str]:
        return [ln for ln in self.run.stdout.splitlines() if ln.startswith("WARN")]

    def lines(self) -> list[str]:
        return self.unit.read_text(encoding="utf-8").splitlines()

    def values(self, key: str) -> list[str]:
        return [ln.split("=", 1)[1] for ln in self.lines() if ln.startswith(key + "=")]


# ── юнит ─────────────────────────────────────────────────────────────────────
def test_the_unit_loads_the_table_file_before_the_network(tmp_path):
    r = _Run(tmp_path)
    head = "\n".join(r.lines()).split("[Service]", 1)[0].splitlines()
    assert f"ConditionPathExists={r.file}" in head, r.lines()
    assert f"ConditionFileIsExecutable={r.nft}" in head, "nft не там — отказ запуска на каждой загрузке"
    assert "DefaultDependencies=no" in head
    assert "network-pre.target" in r.values("Before")[0].split()
    assert r.values("Wants") == ["network-pre.target"]
    assert "network-pre.target" not in " ".join(r.values("After")), "юнит после network-pre — окно не закрыто"
    assert r.values("Type") == ["oneshot"] and r.values("RemainAfterExit") == ["yes"]
    exe, *args = r.values("ExecStart")[0].split()
    assert exe == str(r.nft) and args == ["-f", r.file]
    assert core_value("NFT_SBIN") == "/usr/sbin/nft"
    assert r.values("WantedBy")[0].split() == ["sysinit.target", "nftables.service"]
    assert r.unit.stat().st_mode & 0o777 == 0o644


def test_a_start_of_the_nftables_service_pulls_the_unit_without_touching_it(tmp_path):
    """Запуск службы nftables её хозяином (после `stop` PartOf снял и юнит) поднимает и юнит; сама служба
    установкой не включается и не запускается — ссылка лишь в её .wants."""
    r = _Run(tmp_path)
    [wanted] = r.values("WantedBy")
    assert "nftables.service" in wanted.split() and "sysinit.target" in wanted.split(), wanted
    assert r.calls() == [f"systemctl enable {UNIT}"], r.calls()


def test_every_update_enables_the_unit_again():
    """Включение у включённого юнита доставляет ссылки переписанного текста — без проверки «уже включён»."""
    body = sh_func(SRC, "gw_guard_unit")
    assert 'systemctl enable "$name"' in body and "is-enabled" not in body
    assert "install_unit" in [ln.strip() for ln in sh_func(SRC, "update_env_steps").splitlines()]


def test_the_unit_follows_the_nftables_service_without_owning_it(tmp_path):
    """Порядок после службы nftables и связь с ней — её старт и перезапуск стирают всё; сама служба
    юнитом и установкой не включается, не останавливается и не перезапускается."""
    r = _Run(tmp_path)
    assert r.values("After") == ["nftables.service"]
    assert r.values("PartOf") == ["nftables.service"]
    assert r.values("ReloadPropagatedFrom") == ["nftables.service"]
    assert r.values("ExecReload") == r.values("ExecStart")
    assert not [c for c in r.calls() if "nftables" in c or c.startswith("nft")], r.calls()


def test_the_unit_reads_the_file_the_plumbing_script_writes():
    gw = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    etc = re.search(r'^GW_ETC="([^"]+)"', gw, re.M)
    file = re.search(r'^GUARD_FILE="\$GW_ETC/([^"]+)"', gw, re.M)
    assert etc and file, "скрипт обвязки называет файл таблицы иначе"
    assert etc.group(1) == core_value("GW_ETC_DIR") and file.group(1) == "guard.nft"
    assert 'file="$GW_ETC_DIR/guard.nft"' in sh_func(SRC, "gw_guard_unit")


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="нет systemd-analyze")
def test_systemd_accepts_the_unit(tmp_path):
    r = _Run(tmp_path)
    v = subprocess.run(["systemd-analyze", "verify", str(r.unit)], capture_output=True, text=True, timeout=30)
    assert v.returncode == 0, v.stderr


def test_the_unit_is_enabled_but_not_started(tmp_path):
    """Таблица в ядре новее файла (наборы ведёт служба хоста): загрузка файла сейчас откатила бы их."""
    calls = _Run(tmp_path).calls()
    assert calls == [f"systemctl enable {UNIT}"], calls


def test_a_refused_enable_warns_and_the_run_goes_on(tmp_path):
    r = _Run(tmp_path, enable_rc=1)
    assert len(r.warns()) == 1, r.run.stdout


def test_without_the_nft_the_unit_reads_the_install_warns_and_goes_on(tmp_path):
    r = _Run(tmp_path, nft=False)
    assert len(r.warns()) == 1 and r.calls() == [f"systemctl enable {UNIT}"], r.run.stdout
    assert _Run(tmp_path / "ok").warns() == []


def test_the_unit_text_is_on_disk_before_the_single_systemd_reload(tmp_path):
    """Перечитывание systemd до записи текста — юнит не знает до следующего перечитывания."""
    seen = tmp_path / "seen"
    pre = (f'systemctl() {{ echo "systemctl $*" >> "{tmp_path}/systemctl.log"; '
           f'if [ "$1" = daemon-reload ] && [ -f "$GW_GUARD_UNIT_PATH" ]; then : > "{seen}"; fi; return 0; }}')
    u = _Units(tmp_path, SRC, role="gateway", pre=pre)
    assert u.run.returncode == 0, u.run.stderr
    assert seen.exists(), u.calls()


# ── подъём скриптом обвязки после своей загрузки таблицы ────────────────────
GW = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")


def _boot_up(tmp: Path, *, enabled: bool, active: bool) -> list[str]:
    log = tmp / "calls.log"
    stub = (f'systemctl() {{ echo "systemctl $*" >> "{log}"; case "$1" in '
            f'is-enabled) return {0 if enabled else 1} ;; is-active) return {0 if active else 3} ;; esac; return 0; }}')
    prog = "\n".join(["set -eu", "MODE=apply", stub, sh_func(GW, "show"), sh_func(GW, "run_t"),
                      sh_func(GW, "guard_boot_up"), "guard_boot_up", "echo AFTER"])
    r = subprocess.run(["sh", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and "AFTER" in r.stdout, r.stdout + r.stderr
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_the_plumbing_run_starts_an_enabled_idle_unit_without_waiting(tmp_path):
    calls = _boot_up(tmp_path, enabled=True, active=False)
    assert calls[-1] == f"systemctl start --no-block {UNIT}", calls


@pytest.mark.parametrize("enabled, active", [(False, False), (True, True)], ids=["not-enabled", "running"])
def test_the_plumbing_run_leaves_a_disabled_or_running_unit_alone(tmp_path, enabled, active):
    calls = _boot_up(tmp_path, enabled=enabled, active=active)
    assert not [c for c in calls if c.startswith("systemctl start")], calls


def test_the_unit_goes_up_right_after_the_script_loads_its_table():
    """Файл равен ядру только сразу после своей загрузки: позже такт агента меняет наборы."""
    lines = [ln.strip() for ln in GW.splitlines()]
    at = lines.index('run nft -f "$GUARD_FILE"')
    assert lines[at + 1] == "guard_boot_up", lines[at:at + 3]
    assert lines.count("guard_boot_up") == 1


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_install_unit_puts_the_unit_on_the_gateway_only(tmp_path, role):
    u = _Units(tmp_path, SRC, role=role)
    assert u.run.returncode == 0, u.run.stderr
    unit = tmp_path / core_value("GW_GUARD_UNIT_PATH").lstrip("/")
    assert unit.exists() == (role == "gateway")
    calls = u.calls()
    assert (f"systemctl enable {UNIT}" in calls) == (role == "gateway"), calls
    if role == "gateway":
        assert calls.count("systemctl daemon-reload") == 1
        assert calls.index("systemctl daemon-reload") < calls.index(f"systemctl enable {UNIT}")
        assert not [c for c in calls if c.startswith(("systemctl start", "systemctl restart")) and UNIT in c]


# ── снятие ───────────────────────────────────────────────────────────────────
def _gone(h: _Host) -> bool:
    calls = h.calls()
    return f"systemctl disable --now {UNIT}" in calls and f"rm -f {UNIT_DIR}{UNIT}" in calls


def test_uninstall_removes_the_unit_with_the_plumbing(tmp_path):
    h = _Host(tmp_path)
    h.put(UNIT_DIR + UNIT, "[Unit]\n")
    r = _post(h, "gateway", yes=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _gone(h), h.calls()


class _Asked(_Host):
    """Вопрос человеку — строкой журнала; ответ «нет»."""

    def stubs(self) -> str:
        return super().stubs() + '\nconfirm() { _j "confirm"; return 1; }'


def test_the_unit_alone_offers_the_removal_and_stays_with_kept_plumbing(tmp_path):
    (tmp_path / "bare").mkdir(); (tmp_path / "unit").mkdir()
    bare = _Asked(tmp_path / "bare")
    assert _post(bare, "gateway", yes=False).returncode == 0
    h = _Asked(tmp_path / "unit")
    h.put(UNIT_DIR + UNIT, "[Unit]\n")
    r = _post(h, "gateway", yes=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert h.calls().count("confirm") == bare.calls().count("confirm") + 1, "юнит один — а вопроса о снятии нет"
    assert not [c for c in h.calls() if UNIT in c], h.calls()


def test_the_wiping_installer_removes_the_unit(tmp_path):
    h = _Host(tmp_path)
    h.put(UNIT_DIR + UNIT, "[Unit]\n")
    r = _wipe(h, role="gateway")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _gone(h), h.calls()


# ── копия рядом с прежним кодом и откат ──────────────────────────────────────
def _units_run(tmp: Path, call: str, *, start: int = 0) -> list[str]:
    log = tmp / "systemctl.log"
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp), f'UNIT_PATH="{tmp}/awg-bot.service"',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; return 0; }}',
        'log() { echo "LOG $*"; }; warn() { echo "WARN $*"; }',
        f'PREV_UNITS=".prev-units"; UNITS_CHANGED=0; IN_CORE_START={start}',
        *(sh_func(SRC, n) for n in ("prev_data_units", "prev_units_put", "prev_units_save")), call])
    r = _bash(prog)
    assert r.returncode == 0, r.stdout + r.stderr
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _unit(tmp: Path) -> Path:
    p = tmp / core_value("GW_GUARD_UNIT_PATH").lstrip("/")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def test_the_copy_next_to_the_previous_code_takes_the_unit(tmp_path):
    _unit(tmp_path).write_text("# DUMMY gw guard\n", encoding="utf-8")
    code = tmp_path / "code"
    code.mkdir()
    _units_run(tmp_path, f'prev_units_save "{code}"')
    assert (code / ".prev-units" / UNIT).read_text(encoding="utf-8") == "# DUMMY gw guard\n"


@pytest.mark.parametrize("start", [0, 1], ids=["outside", "from-core-start"])
def test_the_return_to_a_version_without_the_unit_takes_it_off(tmp_path, start):
    """И из запуска службы хоста: оставленный файл следующее обновление взяло бы за юнит прежней версии."""
    _unit(tmp_path).write_text("# DUMMY gw guard\n", encoding="utf-8")
    copy = tmp_path / "copy"
    copy.mkdir()
    calls = _units_run(tmp_path, f'prev_units_put "{copy}"', start=start)
    assert f"systemctl disable {UNIT}" in calls, calls
    assert not _unit(tmp_path).exists()


def test_from_the_host_service_start_only_its_own_unit_file_stays(tmp_path):
    """Юнит службы хоста исполняет этот запуск: удалённый из-под него файл systemd помнил бы как not-found."""
    core = tmp_path / core_value("CORE_UNIT_PATH").lstrip("/")
    core.parent.mkdir(parents=True, exist_ok=True)
    core.write_text("# DUMMY core\n", encoding="utf-8")
    copy = tmp_path / "copy"
    copy.mkdir()
    calls = _units_run(tmp_path, f'prev_units_put "{copy}"', start=1)
    assert f"systemctl disable {core.name}" in calls and core.exists(), calls


def test_the_return_to_a_version_with_the_unit_puts_its_text_back(tmp_path):
    _unit(tmp_path).write_text("# DUMMY new text\n", encoding="utf-8")
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / UNIT).write_text("# DUMMY previous text\n", encoding="utf-8")
    calls = _units_run(tmp_path, f'prev_units_put "{copy}"')
    assert _unit(tmp_path).read_text(encoding="utf-8") == "# DUMMY previous text\n"
    assert f"systemctl disable {UNIT}" not in calls


# ── ожидание таблицы в конце установки сервера ──────────────────────────────
class _Wait:
    """`guard_wait` с таблицей, которая появляется после `appear` неудачных опросов (None — никогда);
    `sleep` — счётчик без ожидания."""

    def __init__(self, tmp: Path, *, appear: int | None, timeout: float = 30, stub: bool = True):
        self.log = tmp / "calls.log"
        left = tmp / "left"
        left.write_text(f"{-1 if appear is None else appear}\n", encoding="utf-8")
        # своя локальная: имя переменной вызывающего подставной не трогает (у bash видимость динамическая)
        nft = (f'nft() {{ local k; echo "nft $*" >> "{self.log}"; k=$(cat "{left}"); [ "$k" -ge 0 ] || return 1; '
               f'[ "$k" -eq 0 ] && return 0; echo $((k - 1)) > "{left}"; return 1; }}')
        # stub=False — nft по PATH нет: опрос идёт программой по пути юнита (подставной файл)
        sbin = tmp / "sbin-nft"
        sbin.write_text(f'#!/bin/sh\necho "sbin $*" >> "{self.log}"\nexit 0\n', encoding="utf-8")
        sbin.chmod(0o755)
        prog = "\n".join([
            "set -euo pipefail", f'CORE_SERVICE="{core_value("CORE_SERVICE")}"', f'NFT_SBIN="{sbin}"',
            nft if stub else "",
            f'sleep() {{ echo "sleep $*" >> "{self.log}"; }}',
            'log() { echo "LOG $*"; }; ok() { echo "OK $*"; }; warn() { echo "WARN $*"; }',
            re.search(r"^GUARD_WAIT_S=\d+", SRC, re.M).group(0),  # type: ignore[union-attr]
            sh_func(SRC, "guard_wait"), "guard_wait", "echo AFTER"])
        self.run = _bash(prog, timeout=timeout)

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def lines(self, tag: str) -> list[str]:
        return [ln for ln in self.run.stdout.splitlines() if ln.startswith(tag)]


def test_a_table_already_there_is_not_waited_for(tmp_path):
    w = _Wait(tmp_path, appear=0)
    assert w.run.returncode == 0 and "AFTER" in w.run.stdout, w.run.stderr
    assert w.calls() == ["nft list table inet awg_bot_guard"]
    assert w.lines("WARN") == [] and w.lines("LOG") == []


def test_the_install_waits_until_the_table_appears(tmp_path):
    w = _Wait(tmp_path, appear=3)
    assert w.run.returncode == 0 and "AFTER" in w.run.stdout, w.run.stderr
    # три неудачных опроса: первый — до ожидания, между остальными — по секунде
    assert [c for c in w.calls() if c.startswith("sleep")] == ["sleep 1"] * 2
    assert w.lines("WARN") == [] and len(w.lines("OK")) == 1


def test_a_table_that_never_appears_is_waited_for_thirty_seconds_and_the_install_goes_on(tmp_path):
    w = _Wait(tmp_path, appear=None, timeout=10)
    assert w.run.returncode == 0 and "AFTER" in w.run.stdout, w.run.stdout + w.run.stderr
    assert re.search(r"^GUARD_WAIT_S=30\s", SRC, re.M), "потолок ожидания — не 30 с"
    assert [c for c in w.calls() if c.startswith("sleep")] == ["sleep 1"] * 30
    assert len(w.lines("WARN")) == 1 and w.lines("OK") == [], w.run.stdout


def test_without_nft_on_the_path_the_wait_asks_the_program_the_unit_runs(tmp_path):
    """Под su без «-» в PATH нет /usr/sbin: опрос идёт программой по пути юнита, а не отказом «нет команды»."""
    w = _Wait(tmp_path, appear=0, stub=False)
    assert w.run.returncode == 0 and "AFTER" in w.run.stdout, w.run.stderr
    assert w.calls() == ["sbin list table inet awg_bot_guard"], w.calls()


def test_the_server_install_ends_with_the_wait_before_the_map():
    tail = [ln.strip() for ln in _func(CLI, "server_tail").splitlines()]
    at = tail.index("guard_wait")
    bot = next(i for i, ln in enumerate(tail) if ln.startswith("bot_step"))
    assert bot < at < tail.index('print_map "$state"'), tail
