"""`awg-bot uninstall`: хвост (`__post_uninstall`) идёт копией скрипта из
временного каталога, когда каталога установки уже нет. awg-bot.sh читает свои
части при разборе (`. "$SELF_DIR/install/lib/update.sh"`, `rollback.sh`), и
копия обязана уехать вместе с ними: одинокая копия в /tmp падала на первой же
строке чтения — хвост не выполнялся вовсе.

Здесь копию делает настоящий `cmd_uninstall` из настоящей поставки, разложенной
во временный «каталог установки», а потом копия запускается сама по себе, из
другого каталога (`help` — без действий на машине прогона). Плюс: снятие без
core.env не падает молча под pipefail (роль — пусто, строка об этом), хвост
под `set -e` доходит до конца, даже когда интерфейса зонда уже нет, и в конце
убирает временный каталог целиком.

Цена ошибки: `awg-bot uninstall` снимает сервис и код, а данные и секреты не
спрошены, линк шлюза и его юнит, обвязка РФ-доступа, линк пары, гостевая зона
с расшифрованными данными основы в памяти, пространство зондов кворума и
таблицы nft остаются на хосте; переустановка встаёт поверх мусора.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, etc_globals, put_core_env
from tests5.scripts._parts import CLI, GATE_OFF, _Host, _func, _rooted, tail_part

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]


def _stage(tmp: Path, *, role: str | None) -> Path:
    """Каталог установки из настоящей поставки: awg-bot.sh, install/lib, скрипт зоны."""
    inst = tmp / "opt" / "awg-bot"
    (inst / "install" / "lib").mkdir(parents=True)
    shutil.copy(ROOT / "awg-bot.sh", inst / "awg-bot.sh")
    for lib in (ROOT / "install" / "lib").glob("*.sh"):
        shutil.copy(lib, inst / "install" / "lib" / lib.name)
    (inst / "install" / "reserve-zone-setup.sh").write_text("# DUMMY zone script\n", encoding="utf-8")
    (tmp / "etc").mkdir()
    if role is not None:
        put_core_env(tmp / "etc", role)
    return inst


def _uninstall(tmp: Path, *, role: str | None) -> tuple[subprocess.CompletedProcess, dict]:
    inst = _stage(tmp, role=role)
    seen = tmp / "exec.txt"
    (tmp / "t").mkdir()
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{inst}"; SERVICE=awg-bot; DATA_DIR="{tmp / "data"}"', etc_globals(tmp, etc=tmp / "etc"),
        f'SELF_PATH="{inst}/awg-bot.sh"; SELF_DIR="{inst}"',
        f'UNIT_PATH="{tmp / "unit"}"; SELF_LINK="{tmp / "link"}"', core_globals(tmp),
        "require_root() { :; }; confirm() { return 0; }; systemctl() { :; }; update_guard_disarm() { :; }",
        "prev_data_gone() { :; }",
        "userdel() { :; }",
        'warn() { echo "WARN $*" >&2; }; ok() { :; }; log() { :; }',
        # exec — журнал: настоящий хвост на машине прогона не запускается
        f'exec() {{ {{ echo "role=$AWG_ROLE"; echo "zone=$AWG_ZONE_SCRIPT"; echo "dir=$AWG_UNINSTALL_DIR"; '
        f'echo "argv=$*"; }} > "{seen}"; }}',
        core_funcs(CLI), _func(CLI, "install_role"), _func(CLI, "engine_copy"), _func(CLI, "cmd_uninstall"), GATE_OFF, "cmd_uninstall"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp / "t")})
    got = {}
    if seen.exists():
        for line in seen.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            got[k] = v
    return r, got


def test_the_tail_copy_runs_on_its_own_after_the_install_dir_is_gone(tmp_path):
    r, got = _uninstall(tmp_path, role="server")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (tmp_path / "opt" / "awg-bot").exists(), "предусловие: код снят до хвоста"
    argv = got["argv"].split()
    assert argv[0] == "bash" and argv[-1] == "__post_uninstall", got
    copy = Path(argv[1])
    assert copy.is_file() and copy.parent == Path(got["dir"]), got
    assert (copy.parent / "install" / "lib" / "update.sh").is_file()
    assert (copy.parent / "install" / "lib" / "rollback.sh").is_file()
    assert (copy.parent / "install" / "lib" / "release.sh").is_file()
    assert got["zone"] and Path(got["zone"]).read_text(encoding="utf-8") == "# DUMMY zone script\n"
    assert Path(got["zone"]).parent == copy.parent, "копия зоны — в том же каталоге, уходит вместе с ним"
    # копия читает свои части при разборе: запуск из постороннего каталога
    # должен дойти до разбора глагола, а не упасть на `. …/install/lib/…`
    run = subprocess.run(["bash", str(copy), "help"], capture_output=True, text=True, timeout=30,
                         cwd="/", env={"PATH": "/usr/bin:/bin"})
    assert run.returncode == 0, run.stdout + run.stderr
    assert "awg-bot uninstall" in run.stdout


def test_the_tail_copy_dir_is_private(tmp_path):
    _r, got = _uninstall(tmp_path, role="server")
    assert (Path(got["dir"]).stat().st_mode & 0o077) == 0, "каталог копии читают посторонние"


@pytest.mark.parametrize("role,want", [("gateway", "gateway"), (None, "server")], ids=["gateway", "no-core-env"])
def test_the_role_reaches_the_tail_and_a_missing_core_env_is_not_a_silent_exit(tmp_path, role, want):
    r, got = _uninstall(tmp_path, role=role)
    assert r.returncode == 0, f"снятие оборвалось кодом {r.returncode}: {r.stderr}"
    assert got.get("role") == want, got
    if role is None:
        assert "роль установки не прочитана" in r.stderr, r.stderr


# ── хвост: под set -e до конца и уборка временного каталога ─────────────────

def _tail(h: _Host, uninstall_dir: Path, *, ip_addr_fails: bool, extra: str = "") -> subprocess.CompletedProcess:
    fail = "return 1" if ip_addr_fails else "return 0"
    prog = "\n".join([
        "set -euo pipefail", h.stubs(), core_globals("$R"), extra,
        f'ip() {{ _j "ip $*"; [ "$1 $2" = "-4 addr" ] && {fail}; return 1; }}',
        'awg() { return 0; }',
        'setsid() { _j "setsid $*"; }',
        f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"',
        f'SELF_DIR="{uninstall_dir}"; SELF_PATH="{uninstall_dir}/awg-bot.sh"',
        f'AWG_UNINSTALL_DIR="{uninstall_dir}"', "AWG_ROLE=server", "unset AWG_ZONE_SCRIPT",
        tail_part(), _rooted(_func(CLI, "cmd_post_uninstall")), "cmd_post_uninstall", "wait"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


@pytest.fixture()
def probe_host(tmp_path):
    h = _Host(tmp_path)
    # каталог AWG по умолчанию (настройки его не называют) под корнем теста; интерфейс — свой: модель у службы хоста
    h.put("/host/etc/amnezia/amneziawg/awg0.conf",
          "[Interface]\nAddress = 10.8.1.1/24\nAddress = 169.254.88.1/24\n\n"
          "[Peer]\nPublicKey = DUMMY\nAllowedIPs = 169.254.88.2/32\n").chmod(0o600)
    h.put("/var/lib/awg-core/iface/awg0.json", "{}")
    d = tmp_path / "awg-bot-uninstall.X"
    d.mkdir()
    return h, Path(str(d.resolve()))


def test_the_tail_survives_a_vanished_probe_interface_under_errexit(probe_host):
    """`ip -4 addr show dev …` упал (интерфейса уже нет) — под pipefail и set -e
    конвейер обрывал хвост посреди зачистки."""
    h, d = probe_host
    r = _tail(h, d, ip_addr_fails=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OK Готово." in r.stdout, r.stdout
    path = h.root / "host/etc/amnezia/amneziawg/awg0.conf"
    assert "169.254.88." not in path.read_text(encoding="utf-8"), "пиры зондов и адрес ответчика остались в конфиге"
    assert (path.stat().st_mode & 0o077) == 0, f"конфиг с приватным ключом стал {oct(path.stat().st_mode)}"


def test_the_tail_removes_its_whole_temp_dir_last(probe_host):
    h, d = probe_host
    r = _tail(h, d, ip_addr_fails=False)
    assert r.returncode == 0, r.stdout + r.stderr
    last = [c for c in h.calls() if c.startswith("setsid ")]
    assert last == [f"setsid sh -c sleep 1; rm -rf '{d}'"], last


def _cleanup_calls(h: _Host) -> list[str]:
    return [c for c in h.calls() if c.startswith(("setsid ", "systemd-run "))]


@pytest.mark.parametrize("started", [True, False], ids=["started", "refused"])
def test_the_cleanup_goes_to_systemd_outside_the_login_session(probe_host, started):
    """Под systemd уборка — отдельной службой: закрытый терминал её не снимает. systemd
    отказал — прежний путь."""
    h, d = probe_host
    (h.root / "run" / "systemd" / "system").mkdir(parents=True)
    rc = 0 if started else 1
    r = _tail(h, d, ip_addr_fails=False, extra=f'systemd-run() {{ _j "systemd-run $*"; return {rc}; }}')
    assert r.returncode == 0, r.stdout + r.stderr
    run = f"systemd-run --no-block --collect --quiet /bin/sh -c sleep 1; rm -rf '{d}'"
    want = [run] if started else [run, f"setsid sh -c sleep 1; rm -rf '{d}'"]
    assert _cleanup_calls(h) == want, h.calls()


def test_without_systemd_running_the_cleanup_keeps_the_old_path(probe_host):
    """Программа есть, а systemd не запущен (контейнер) — к нему не обращаемся."""
    h, d = probe_host
    r = _tail(h, d, ip_addr_fails=False, extra='systemd-run() { _j "systemd-run $*"; }')
    assert r.returncode == 0, r.stdout + r.stderr
    assert _cleanup_calls(h) == [f"setsid sh -c sleep 1; rm -rf '{d}'"], h.calls()


def test_a_tail_not_run_from_its_temp_dir_removes_only_itself(probe_host, tmp_path):
    """Каталог в AWG_UNINSTALL_DIR — не каталог запущенной копии: целиком не сносим."""
    h, _d = probe_host
    other = tmp_path / "other"
    other.mkdir()
    prog_dir = Path(str((tmp_path / "awg-bot-uninstall.X").resolve()))
    r = subprocess.run(["bash", "-c", "\n".join([
        "set -euo pipefail", h.stubs(), core_globals("$R"), 'ip() { return 1; }', 'awg() { return 0; }',
        'setsid() { _j "setsid $*"; }',
        f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"',
        f'SELF_DIR="{prog_dir}"; SELF_PATH="{prog_dir}/awg-bot.sh"', f'AWG_UNINSTALL_DIR="{other}"',
        "AWG_ROLE=server", "unset AWG_ZONE_SCRIPT",
        tail_part(), _rooted(_func(CLI, "cmd_post_uninstall")), "cmd_post_uninstall", "wait"])],
        capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    last = [c for c in h.calls() if c.startswith("setsid ")]
    assert last == [f"setsid sh -c sleep 1; rm -f '{prog_dir}/awg-bot.sh'"], last


# ── снос установщиком — тот же список, что хвост uninstall ──────────────────

_TEARDOWN = (r"ip netns del [\w-]+", r"ip rule del [\w -]+?(?= 2>)", r"[\w.-]+\.sh\"? --[\w-]+",
             r"nft delete table inet \w+", r"ip link del \w+", r"systemctl (?:disable --now|stop) [\w@ .-]+?(?= 2>)")


def _teardown_steps(body: str) -> set[str]:
    out: set[str] = set()
    for pat in _TEARDOWN:
        out |= {m.replace('"', "").strip() for m in re.findall(pat, body)}
    return out


def test_the_wiping_installer_takes_down_everything_the_uninstall_tail_does():
    """`wipe_previous` обещает «то же, что awg-bot uninstall с ответами «да»»:
    каждый шаг снятия хвоста (пространства, ip rule, скрипты обвязки с режимом
    снятия, таблицы nft, юниты) есть и у сноса. Расхождение — линк к резерву
    шлюза, пространство зондов кворума или правило транзита РФ второй стороны
    переживали «удалить вместе с данными» и мешали чистой установке."""
    from tests5.scripts._parts import INSTALLER
    tail = _teardown_steps(_func(CLI, "cmd_post_uninstall"))
    wipe = _teardown_steps(_func(INSTALLER, "wipe_previous"))
    assert {"ip netns del awg-quo", "ip rule del pref 151", "reserve-gw-setup.sh --remove"} <= tail, tail
    # dnsmasq шлюза при сносе выключает скрипт его обвязки по своей отметке (routing-gw-setup.sh --rollback):
    # хвост прячет от скрипта отметку и решает сам, снос отметку не прячет
    assert not tail - wipe - {"systemctl disable --now dnsmasq"}, f"снос установщиком не делает: {sorted(tail - wipe)}"


def test_the_installer_reads_a_missing_core_env_as_an_empty_role(tmp_path):
    from tests5.scripts._parts import INSTALLER
    prog = "\n".join(["set -euo pipefail", f'ETC_DIR="{tmp_path}/etc"', 'log() { echo "LOG $*"; }',
                      _func(INSTALLER, "installed_role"), 'r="$(installed_role)"', 'echo "role=[$r]"'])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, f"установщик оборвался молча кодом {r.returncode}"
    assert "role=[]" in r.stdout and "не прочитана" in r.stderr, r.stdout + r.stderr
