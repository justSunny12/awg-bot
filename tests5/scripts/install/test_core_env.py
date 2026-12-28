"""Файл окружения службы хоста `core/core.env` и раскладка настроек частей (awg-bot.sh `core_get`,
`core_set`, `core_env_seed`, `seed_conf`, первый прогон `reconfigure --first-run`).

core.env — роль и пути хоста строками `КЛЮЧ=значение`: его читают systemd (юнит службы хоста,
`EnvironmentFile=`) и common/config.role(), пишет только установщик. Шаблоны настроек поставки
`conf/agent`, `conf/bot` раскладываются в каталоги частей под каталогом настроек.

Цена ошибки: роль, не записанная до юнита, — служба хоста выходит кодом 2 и перезапускается
каждые 5 с; значение не по форме в файле, который systemd читает от root, — лишнее присваивание
в окружении службы хоста; настройки частей с правами для всех — адреса устройств и почта видны
любому пользователю хоста; досев, переписавший файл, — потерянные правки человека.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_value, etc_globals, fake_cmd, flat
from tests5.scripts._parts import GATE_OFF, _func

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
HEADER = "# DUMMY header\n"


def _sh(tmp: Path, *lines: str, path: str = "/usr/bin:/bin") -> subprocess.CompletedProcess:
    src = flat()
    prog = "\n".join(["set -euo pipefail", etc_globals(tmp, etc=tmp / "etc"),
                      f'AWG_CONF_DEFAULT="{core_value("AWG_CONF_DEFAULT")}"',
                      'die() { echo "DIE $*" >&2; exit 1; }; log() { echo "LOG $*"; }',
                      f'AGENT_USER="{core_value("AGENT_USER")}"; BOT_USER="{core_value("BOT_USER")}"',
                      # владельцев на машине прогона не сменить: журнал вызовов
                      'chown() { echo "CHOWN $*"; }',
                      # копию делает пользователь части: журнал, затем сама команда
                      'runuser() { echo "RUNUSER $2 ${*: -1}"; shift 3; "$@"; }',
                      core_funcs(src), _func(src, "seed_conf"), *lines])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": path, "TMPDIR": str(tmp)})


def _env(tmp: Path) -> Path:
    return tmp / "etc" / "core" / "core.env"


def _put(tmp: Path, text: str) -> Path:
    path = _env(tmp)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ── core_get ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, want", [
    ("AWG_CORE_AWG_DIR=/srv/awg\n", "/srv/awg"),
    (HEADER + "AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR=/srv/awg\n", "/srv/awg"),
    ('AWG_CORE_AWG_DIR="/srv/awg"\n', "/srv/awg"),
    ("AWG_CORE_AWG_DIR='/srv/awg'\n", "/srv/awg"),
    ("AWG_CORE_AWG_DIR=/srv/a=b\n", "/srv/a=b"),
    ("AWG_CORE_AWG_DIR=/srv/first\nAWG_CORE_AWG_DIR=/srv/second\n", "/srv/first"),
    ("# AWG_CORE_AWG_DIR=/srv/commented\nAWG_CORE_AWG_DIR=/srv/awg\n", "/srv/awg"),
], ids=["bare", "among-others", "double-quoted", "single-quoted", "equals-in-value", "first-line", "comment"])
def test_core_get_reads_the_value_the_way_systemd_and_common_config_do(tmp_path, text, want):
    _put(tmp_path, text)
    r = _sh(tmp_path, 'v="$(core_get AWG_CORE_AWG_DIR)"; echo "v=[$v]"')
    assert r.returncode == 0 and f"v=[{want}]" in r.stdout, r.stdout + r.stderr


def test_core_get_without_the_key_is_empty_and_without_the_file_fails(tmp_path):
    _put(tmp_path, "AWG_CORE_ROLE=server\n")
    r = _sh(tmp_path, 'v="$(core_get AWG_CORE_AWG_DIR)"; echo "v=[$v] rc=$?"')
    assert "v=[] rc=0" in r.stdout, r.stdout + r.stderr
    _env(tmp_path).unlink()
    r = _sh(tmp_path, 'rc=0; v="$(core_get AWG_CORE_ROLE)" || rc=$?; echo "v=[$v] rc=$rc"')
    assert "v=[] rc=1" in r.stdout, r.stdout + r.stderr


def test_core_get_takes_the_role_common_config_takes(tmp_path, monkeypatch):
    """Одно и то же содержимое — одна и та же роль у установщика и у common.config.role()."""
    from awgbot.common import config
    text = HEADER + "  AWG_CORE_ROLE = \"gateway\"  \nAWG_CORE_ROLE=server\n"
    path = _put(tmp_path, text)
    monkeypatch.setattr(config, "CORE_ENV", path)
    r = _sh(tmp_path, 'echo "v=[$(core_get AWG_CORE_ROLE)]"')
    assert f"v=[{config.role()}]" in r.stdout and config.role() == "gateway", r.stdout


# ── core_set ─────────────────────────────────────────────────────────────────

def test_core_set_creates_the_file_with_its_header_and_root_only_modes(tmp_path):
    r = _sh(tmp_path, "core_set AWG_CORE_ROLE server", 'echo "changed=$CORE_ENV_CHANGED"')
    assert r.returncode == 0 and "changed=1" in r.stdout, r.stdout + r.stderr
    path = _env(tmp_path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[-1] == "AWG_CORE_ROLE=server" and all(ln.startswith("#") for ln in lines[:-1]) and lines[:-1], lines
    assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
    assert [p.name for p in path.parent.iterdir()] == ["core.env"], "временный файл остался"


def test_core_set_replaces_the_first_line_and_keeps_the_others(tmp_path):
    _put(tmp_path, HEADER + "AWG_CORE_ROLE=gateway\nAWG_CORE_AWG_DIR=/srv/awg\nAWG_CORE_ROLE=gateway\n# DUMMY tail\n")
    r = _sh(tmp_path, "core_set AWG_CORE_ROLE server")
    assert r.returncode == 0, r.stderr
    assert _env(tmp_path).read_text(encoding="utf-8") == (
        HEADER + "AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR=/srv/awg\n# DUMMY tail\n")


def test_core_set_appends_a_key_the_file_has_not(tmp_path):
    _put(tmp_path, HEADER + "AWG_CORE_ROLE=server")              # без перевода строки в конце
    r = _sh(tmp_path, "core_set AWG_CORE_AWG_DIR /srv/awg")
    assert r.returncode == 0, r.stderr
    assert _env(tmp_path).read_text(encoding="utf-8") == HEADER + "AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR=/srv/awg\n"


def test_core_set_of_the_same_value_changes_nothing(tmp_path):
    path = _put(tmp_path, HEADER + "AWG_CORE_ROLE=server\n")
    path.chmod(0o600)
    before = path.stat().st_ino
    r = _sh(tmp_path, "core_set AWG_CORE_ROLE server", 'echo "changed=$CORE_ENV_CHANGED"')
    assert r.returncode == 0 and "changed=0" in r.stdout, r.stdout + r.stderr
    assert path.stat().st_ino == before


@pytest.mark.parametrize("key, value", [
    ("AWG_CORE_ROLE", "client"), ("AWG_CORE_ROLE", ""), ("AWG_CORE_AWG_DIR", "relative"),
    ("AWG_CORE_AWG_DIR", "/srv/a b"), ("AWG_CORE_AWG_DIR", "/srv/../etc"),
    ("AWG_CORE_DNSMASQ_CONF", "/etc/awgbot-dns/conf.d/awgbot-routing.conf"), ("AWG_CORE_DNSMASQ_UNIT", "awgbot-dns"),
    ("AWG_CORE_SCRIPTS", "/tmp/x/"), ("AWG_CORE_ROLE", "server\nAWG_CORE_SOCK=/tmp/s"),
], ids=["role-old-word", "role-empty", "dir-relative", "dir-space", "dir-dotdot", "no-key-conf", "no-key-unit",
        "foreign-key", "newline"])
def test_core_set_refuses_a_value_out_of_shape_before_writing(tmp_path, key, value):
    path = _put(tmp_path, HEADER + "AWG_CORE_ROLE=server\n")
    r = _sh(tmp_path, f"core_set {key} '{value}'")
    assert r.returncode != 0 and "DIE" in r.stderr and key in r.stderr, r.stdout + r.stderr
    assert path.read_text(encoding="utf-8") == HEADER + "AWG_CORE_ROLE=server\n"
    assert [p.name for p in path.parent.iterdir()] == ["core.env"]


def test_core_env_seed_writes_the_role_and_the_awg_directory_and_keeps_what_is_there(tmp_path):
    """Файлы и служба своего резолвера пользователей — константы службы хоста: ключей у них нет."""
    _put(tmp_path, HEADER + "AWG_CORE_AWG_DIR=/srv/awg\n")
    r = _sh(tmp_path, "core_env_seed server")
    assert r.returncode == 0, r.stderr
    got = dict(ln.split("=", 1) for ln in _env(tmp_path).read_text(encoding="utf-8").splitlines()
               if ln and not ln.startswith("#"))
    assert got == {"AWG_CORE_ROLE": "server", "AWG_CORE_AWG_DIR": "/srv/awg"}, got


# ── seed_conf ────────────────────────────────────────────────────────────────

def _delivery(tmp: Path) -> Path:
    inst = tmp / "opt"
    shutil.copytree(ROOT / "conf", inst / "conf")
    return inst


def test_seed_conf_lays_out_both_parts_with_root_only_modes(tmp_path):
    inst = _delivery(tmp_path)
    r = _sh(tmp_path, f'INSTALL_DIR="{inst}"', "seed_conf")
    assert r.returncode == 0, r.stderr
    for part in ("agent", "bot"):
        want = sorted(p.name for p in (ROOT / "conf" / part).glob("*.yaml"))
        dst = tmp_path / "etc" / part
        assert sorted(p.name for p in dst.iterdir()) == want and want, part
        assert dst.stat().st_mode & 0o777 == 0o700, part
        for name in want:
            assert (dst / name).read_bytes() == (ROOT / "conf" / part / name).read_bytes(), name
            assert (dst / name).stat().st_mode & 0o777 == 0o600, name
    assert not (tmp_path / "etc" / "conf").exists()
    # каталог — пользователю своей части (без следования ссылке), каждый файл копирует он сам: root по
    # пути в каталоге части не пишет и владельца с режимом там не меняет
    owned = [[w for w in ln.split()[1:] if w != "-h"] for ln in r.stdout.splitlines() if ln.startswith("CHOWN ")]
    assert all("-h" in ln.split() for ln in r.stdout.splitlines() if ln.startswith("CHOWN ")), r.stdout
    copied = [ln.split()[1:] for ln in r.stdout.splitlines() if ln.startswith("RUNUSER ")]
    for part, user in (("agent", core_value("AGENT_USER")), ("bot", core_value("BOT_USER"))):
        dst = tmp_path / "etc" / part
        files = sorted(str(dst / p.name) for p in (ROOT / "conf" / part).glob("*.yaml"))
        assert [path for who, path in owned if path.startswith(f"{dst}")] == [str(dst)], (part, owned)
        assert sorted(path for who, path in copied if path.startswith(f"{dst}/") and who == user) == files, (part, copied)


def test_seed_conf_leaves_the_files_that_are_there(tmp_path):
    inst = _delivery(tmp_path)
    own = tmp_path / "etc" / "agent" / "network.yaml"
    own.parent.mkdir(parents=True)
    own.write_text("# DUMMY own settings\n", encoding="utf-8")
    r = _sh(tmp_path, f'INSTALL_DIR="{inst}"', "seed_conf")
    assert r.returncode == 0, r.stderr
    assert own.read_text(encoding="utf-8") == "# DUMMY own settings\n"
    assert (tmp_path / "etc" / "agent" / "updates.yaml").is_file()


# ── первый прогон сервера ────────────────────────────────────────────────────

_INIT = "#!/bin/sh\necho CREATED=1\necho LISTEN_PORT=51820\necho SUBNET_PREFIX=192.0.2\necho SERVER_ADDR=192.0.2.1\necho AWG_IF=awg0\n"
_STEPS = ("require_root", "tty_here", "ensure_resolver_sets", "ensure_fw_tools", "ensure_time_sync", "ensure_awg_kernel", "ensure_python", "ensure_venv_ready", "ensure_ping",
          "build_venv", "ensure_resolver", "configure_topology_auto", "bot_step", "admin_first_code", "print_map", "cleanup_delivery", "release_first_keep",
          "parts_users", "parts_dirs", "agent_up")


def test_the_first_run_writes_the_role_and_the_awg_dir_before_the_units(tmp_path):
    """Первый прогон сервера: роль `server` и каталог конфигов AWG — в core.env до записи
    юнитов (юнит службы хоста читает их файлом), топология — в настройки агента; служба
    хоста запускается, токена не спрашивают."""
    inst = _delivery(tmp_path)
    (inst / "awgbot").mkdir(); (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    (inst / "install").mkdir(); (inst / "install" / "awg-server-init.sh").write_text(_INIT, encoding="utf-8")
    log = tmp_path / "steps.log"
    src = flat()
    stubs = "".join(f'{n}() {{ echo "{n}" >> "{log}"; }}\n' for n in _STEPS)
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path / "data"}"; SERVICE=awg-bot; CORE_SERVICE=awg-core; ADVANCED=0',
        f'AWG_STATE="{tmp_path / "etc" / "awg.state"}"; AWG_LOCK_FILE="{tmp_path / "none.lock"}"; GW_JOIN=""',
        stubs, 'ok() { :; }; warn() { :; }; sleep() { :; }; guard_wait() { :; }',
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; }}',
        f'install_unit() {{ cat "$CORE_ENV" >> "{log}"; echo install_unit >> "{log}"; }}',
        "AGENT_USER=awg-agent; BOT_USER=awg-bot",
        *(_func(src, n) for n in ("yaml_get", "part_owner", "part_run", "part_read", "yaml_set", "yaml_get_in", "awg_state_set",
                                  "install_role", "is_gateway_role", "bot_tool", "awg_server_conf", "awg_server_read",
                                  "ensure_awg_server", "core_first_up", "server_tail", "cmd_reconfigure")),
        "lock_get() { :; }", GATE_OFF,
        "cmd_reconfigure --first-run",
    ])
    # BSD sed не понимает `-i -E` в том виде, как пишет скрипт под GNU
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    fake_cmd(bin_dir / "sed",
             '#!/bin/sh\nif /usr/bin/sed --version >/dev/null 2>&1; then exec /usr/bin/sed "$@"; fi\n'
             'if [ "$1" = "-i" ] && [ "$2" = "-E" ]; then shift 2; exec /usr/bin/sed -i "" -E "$@"; fi\n'
             'exec /usr/bin/sed "$@"\n')
    r = _sh(tmp_path, prog, path=f"{bin_dir}:/usr/bin:/bin")
    assert r.returncode == 0, r.stdout + r.stderr
    steps = log.read_text(encoding="utf-8").splitlines()
    unit_at = steps.index("install_unit")
    assert "AWG_CORE_ROLE=server" in steps[:unit_at], steps
    assert f'AWG_CORE_AWG_DIR={core_value("AWG_CONF_DEFAULT")}' in steps[:unit_at], steps
    assert "systemctl restart awg-core" in steps[unit_at:], steps
    net = (tmp_path / "etc" / "agent" / "network.yaml").read_text(encoding="utf-8")
    assert '  interface: "awg0"' in net and '  subnet_prefix: "192.0.2"' in net and "  server_port: 51820" in net, net
    assert "conf_dir" not in net
