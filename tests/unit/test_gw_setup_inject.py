"""
routing-gw-setup.sh на шлюзе: данные, которые могли бы стать командой.

- `/etc/awg-gw/firewall.env` читается как данные, а не подключается `.`:
  значение с `;`, `$(…)`, обратными кавычками и лишняя строка `EVIL=1; cmd`
  не исполняются, значения вычищены фильтром формы;
- `UPLINK_IF`, `UPLINK_TABLE`, `TG_MARK` из окружения — по форме, иначе
  отказ кодом 2 до любых действий;
- конфиг из аргумента (`--join`, `--link-apply`, `--uplink`) берётся одной
  копией в `/etc/awg-gw/.conf-in.*`: проверяется и ставится копия, путь
  вызывающего в строки команд не идёт, подмена файла по названному пути после
  взятия копии ничего не меняет, копия убирается при выходе;
- слепки наборов `lan_vpn4`/`lan_vpn_nets4` перед `nft -f` сверяются по
  строению: законный вывод `nft list set` проходит, вторая команда, чужая
  таблица или набор — нет.

Цена ошибки: юнит обвязки `awg-link-gw.service` исполняет всё это от root
при каждой загрузке шлюза и каждом реассерте; `flush ruleset` в слепке
снимает SSH-фильтр и изоляцию пользователей от локальной сети.

Куски скрипта прогоняются под sh из настоящего файла; программы хоста —
подставные с журналом вызовов, всё — во временном каталоге теста; следы
исполнения ищутся там же (команды относительные, текущий каталог — он).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from awgbot.util import wgconf
from tests.conftest import SH, fake_cmd
from tests.unit._gw_setup_common import _helpers
from tests.unit.test_gw_setup_join import _core, _link_conf
from tests.unit.test_gw_setup_script_link_apply import _link_apply_block, _link_host
from tests.unit.test_gw_uplink_script import UPLINK
from tests.unit.test_wgconf_allowed import LINK

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "routing-gw-setup.sh"


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _run(prog: str, cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([SH, "-c", prog], capture_output=True, text=True, cwd=cwd,
                          env={"PATH": "/usr/bin:/bin", **(env or {})})


def _traces(cwd: Path) -> list[str]:
    """Следы исполнения: файлы `pwn*`, которые создала бы команда из данных."""
    return sorted(p.name for p in cwd.glob("pwn*"))


# ── firewall.env ─────────────────────────────────────────────────────────────
def _fw_block(script: str) -> str:
    start = script.index('SSH_ALLOW=""; SSH_ALLOW_RESOLVED=""; SSH_FILTER=""')
    end = script.index('[ "$SSH_FILTER" = "1" ] || SSH_FILTER=0\n', start)
    return script[start:end + len('[ "$SSH_FILTER" = "1" ] || SSH_FILTER=0\n')]


def _fw(script, tmp_path, text: str | None) -> dict:
    env_file = tmp_path / "firewall.env"
    if text is not None:
        env_file.write_text(text, encoding="utf-8")
    prog = (f'set -e\nFW_ENV="{env_file}"\nSSH_PORT="${{SSH_PORT:-22}}"\nADMIN_IPS_EXTRA=""\n'
            + _fw_block(script)
            + 'printf "EXTRA=%s\\nPORT=%s\\nFILTER=%s\\nALLOW=%s\\nRESOLVED=%s\\nEVIL=%s\\n" '
              '"$ADMIN_IPS_EXTRA" "$SSH_PORT" "$SSH_FILTER" "$SSH_ALLOW" "$SSH_ALLOW_RESOLVED" "${EVIL:-}"\n')
    r = _run(prog, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    return dict(line.split("=", 1) for line in r.stdout.splitlines())


def test_a_normal_firewall_env_is_read_as_before(script, tmp_path):
    """Файл, каким его пишут агент и `awg-bot`: значения в кавычках — на месте."""
    got = _fw(script, tmp_path, '# шапка\nADMIN_IPS_EXTRA="10.1.1.1 10.2.0.0/16"\nSSH_PORT="2222"\n'
                                'SSH_FILTER="1"\nSSH_ALLOW="203.0.113.7 host.example.org 198.51.100.0/24"\n'
                                'SSH_ALLOW_RESOLVED="192.0.2.9"\n')
    assert got == {"EXTRA": "10.1.1.1 10.2.0.0/16", "PORT": "2222", "FILTER": "1",
                   "ALLOW": "203.0.113.7 host.example.org 198.51.100.0/24", "RESOLVED": "192.0.2.9", "EVIL": ""}, got


def test_without_the_file_the_defaults_stay(script, tmp_path):
    got = _fw(script, tmp_path, None)
    assert (got["PORT"], got["FILTER"], got["ALLOW"], got["EXTRA"]) == ("22", "0", "", ""), got


@pytest.mark.parametrize("line", [
    'SSH_ALLOW="203.0.113.7; touch pwn1"',
    'SSH_ALLOW="203.0.113.7 $(touch pwn2)"',
    'SSH_ALLOW="203.0.113.7 `touch pwn3`"',
    "SSH_ALLOW=203.0.113.7; touch pwn4",
    "EVIL=1; touch pwn5",
    "touch pwn6",
    'ADMIN_IPS_EXTRA="10.1.1.1 $(touch pwn7)"',
    'SSH_PORT="22; touch pwn8"',
    'SSH_FILTER="1$(touch pwn9)"',
    'SSH_ALLOW_RESOLVED="192.0.2.9 `touch pwn10`"',
], ids=["semicolon", "subst", "backtick", "bare", "extra-line", "bare-command", "extra", "port", "filter",
        "resolved"])
def test_nothing_in_firewall_env_is_executed(script, tmp_path, line):
    got = _fw(script, tmp_path, f'SSH_FILTER="1"\nSSH_PORT="2222"\n{line}\n')
    assert _traces(tmp_path) == [], f"строка {line!r} исполнилась: {_traces(tmp_path)}"
    assert got["EVIL"] == "", "чужой ключ из файла попал в окружение скрипта"
    for key in ("EXTRA", "ALLOW", "RESOLVED"):
        assert not set(got[key]) & set(";$`()'\""), f"{key} не вычищен: {got[key]!r}"
    assert got["PORT"].isdigit() and got["FILTER"] in ("0", "1"), got


@pytest.mark.parametrize("value", ["22; reboot", "abc", "123456", "$(echo 9)", ""])
def test_a_port_that_is_not_a_number_is_22(script, tmp_path, value):
    assert _fw(script, tmp_path, f'SSH_PORT="{value}"\n')["PORT"] == "22"


def test_the_last_line_of_a_key_wins_and_single_quotes_are_stripped(script, tmp_path):
    got = _fw(script, tmp_path, "SSH_PORT='2200'\nSSH_ALLOW='203.0.113.1'\nSSH_PORT=\"2222\"\n")
    assert (got["PORT"], got["ALLOW"]) == ("2222", "203.0.113.1"), got


# ── UPLINK_IF, UPLINK_TABLE, TG_MARK ─────────────────────────────────────────
def _head(script: str, env_file: Path) -> str:
    """Начало скрипта до имени аплинка по умолчанию (проверки формы стоят перед
    ним): только присваивания и чтения; firewall.env — во временном каталоге."""
    end = script.index("UPLINK_IF_DEFAULT=")
    head = script[:end].replace('FW_ENV="$GW_ETC/firewall.env"', f'FW_ENV="{env_file}"')
    assert f'FW_ENV="{env_file}"' in head
    return head + 'echo "HEAD-DONE"\n'


@pytest.mark.parametrize("key, value", [
    ("UPLINK_IF", "awg0;touch pwn"),
    ("UPLINK_IF", "awg0 $(touch pwn)"),
    ("UPLINK_IF", "a" * 16),
    ("UPLINK_IF", "-awg0"),
    ("UPLINK_IF", ".awg0"),
    ("UPLINK_IF", "awg0\nx"),
    ("UPLINK_TABLE", "100;touch pwn"),
    ("UPLINK_TABLE", "x"),
    ("UPLINK_TABLE", "12345678901"),
    ("TG_MARK", "0x1;touch pwn"),
    ("TG_MARK", "0x1 0x2"),
    ("TG_MARK", "mark"),
], ids=lambda v: v if len(v) < 20 else v[:12])
def test_uplink_values_out_of_shape_are_exit_2_before_anything(script, tmp_path, key, value):
    r = _run(_head(script, tmp_path / "fw.env"), tmp_path, {key: value})
    assert r.returncode == 2, f"{key}={value!r}: код {r.returncode}\n{r.stdout}{r.stderr}"
    assert f"ОШИБКА: {key}" in r.stdout and "HEAD-DONE" not in r.stdout, r.stdout
    assert _traces(tmp_path) == []


def _plan(tmp_path: Path, env: dict) -> subprocess.CompletedProcess:
    """Скрипт целиком в режиме показа (без аргументов) от «root»: программы
    хоста подставные, ничего не меняют."""
    bin_dir = tmp_path / "bin"; bin_dir.mkdir(exist_ok=True)
    for name in ("ip", "nft", "iptables", "awg", "awg-quick", "systemctl"):
        fake_cmd(bin_dir / name, f'echo "{name} $*" >> "{tmp_path / "calls.log"}"\nexit 0\n')
    fake_cmd(bin_dir / "id", "echo 0\n")
    return _run(f'. "{SCRIPT}"', tmp_path, {"PATH": f"{bin_dir}:/usr/bin:/bin", "WAN_IF": "eth0", **env})


@pytest.mark.parametrize("key, value", [
    ("WAN_IF", "eth0;touch pwn"),
    ("WAN_IF", "eth0 $(touch pwn)"),
    ("HOST_CONF_DIR", "/etc/amnezia/x;touch pwn"),
    ("HOST_CONF_DIR", "/etc/amnezia/a b"),
], ids=["wan-semicolon", "wan-subst", "conf-dir-semicolon", "conf-dir-space"])
def test_wan_and_conf_dir_out_of_shape_are_exit_2_too(tmp_path, key, value):
    """WAN_IF и HOST_CONF_DIR тоже называет окружение, и оба идут в строки
    `run` (`iptables … -o $WAN_IF`, `install … $HOST_CONF_DIR/…`), которые
    исполняет `sh -c` от root. Шапка скрипта обещает для них ту же проверку
    формы до первого шага и отказ кодом 2."""
    r = _plan(tmp_path, {key: value})
    assert r.returncode == 2, f"{key}={value!r}: код {r.returncode}\n{r.stdout[-600:]}{r.stderr}"
    assert key in r.stdout + r.stderr, r.stdout + r.stderr
    assert _traces(tmp_path) == []


def test_lawful_wan_and_conf_dir_still_go_through_the_plan(tmp_path):
    r = _plan(tmp_path, {"WAN_IF": "eth0", "HOST_CONF_DIR": str(tmp_path / "amneziawg")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "выход в интернет   : eth0" in r.stdout, r.stdout


def test_uplink_values_are_checked_before_arguments_and_any_run(script):
    """Проверки — раньше разбора режима и первой команды `run`: отказ ничего
    не меняет ни в одном режиме."""
    check = script.index('printf \'%s\\n\' "ОШИБКА: TG_MARK не метка"; exit 2')
    assert check < script.index('MODE="plan"; SRC_CONF=""') < script.index("\nrun()  {")


@pytest.mark.parametrize("env", [{}, {"UPLINK_IF": "awg0"}, {"UPLINK_IF": "wg-up.1_x"}, {"UPLINK_TABLE": "4242"},
                                 {"TG_MARK": "0x10"}, {"TG_MARK": "16"}])
def test_uplink_values_in_shape_pass(script, tmp_path, env):
    r = _run(_head(script, tmp_path / "fw.env"), tmp_path, env)
    assert r.returncode == 0 and "HEAD-DONE" in r.stdout, r.stdout + r.stderr


# ── конфиг из аргумента: одна копия ──────────────────────────────────────────
def _taken(script: str) -> str:
    start = script.index('SRC_TAKEN=""')
    return script[start:script.index("\nfi\n", start) + 4]


NASTY = ["x';touch pwn;'.conf", 'x";touch pwn;".conf', "x$(touch pwn).conf", "x`touch pwn`.conf",
         "x conf; touch pwn"]


def _join(script, tmp_path, src: Path, *, swap: str | None = None) -> subprocess.CompletedProcess:
    """Режим --join: проверка, карантин, установка. `swap` — что положить по
    названному пути сразу после взятия копии (подмена после проверки)."""
    bin_dir = tmp_path / "bin"; bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    for name in ("nft", "awg-quick", "ip", "systemctl"):
        fake_cmd(bin_dir / name, f'echo "{name} $*" >> "{log}"\nexit 0\n')
    conf_dir = tmp_path / "amneziawg"; conf_dir.mkdir(exist_ok=True)
    allow = wgconf.ALLOW_LIST
    block = script.index('if [ "$MODE" = "join" ]; then')
    end = script.index("\nfi\n", block) + 4
    swap_line = "" if swap is None else f"printf '%s' '{swap}' > \"$_ORIG\"\n"
    prog = ("set -e\n" + _helpers(script)
            + f'\nMODE=join\nSRC_CONF="$_ORIG"\nLINK_IF=awglink\nHOST_CONF_DIR="{conf_dir}"\n'
            f'GW_ETC="{tmp_path / "awg-gw"}"\nAWG_QUICK=awg-quick\nJOIN_TABLE="inet awg_gw_join"\nIFACE_NETS=""\n'
            + _taken(script) + swap_line
            + _core(script)
            + f'\nallow_list_path() {{ printf "%s" "{allow}"; [ -f "{allow}" ]; }}\n'
            + 'install_self() { :; }\n'
            + script[block:end])
    return _run(prog, tmp_path, {"PATH": f"{bin_dir}:/usr/bin:/bin", "_ORIG": str(src)})


@pytest.mark.parametrize("name", NASTY)
def test_join_with_a_nasty_file_name_installs_it_and_runs_nothing(script, tmp_path, name):
    """Имя файла с апострофом, кавычкой, `$(…)` или `;` — путь, а не команда:
    прежде `run "install -m 600 '$SRC_CONF' …"` исполнял его от root."""
    src = tmp_path / name
    src.write_text(_link_conf(), encoding="utf-8")
    r = _join(script, tmp_path, src)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _traces(tmp_path) == [], f"имя файла исполнилось: {_traces(tmp_path)}"
    assert (tmp_path / "amneziawg" / "awglink.conf").read_text(encoding="utf-8") == _link_conf()
    assert name not in r.stdout, "путь вызывающего попал в строку команды"


def test_join_installs_the_checked_copy_even_if_the_path_is_swapped(script, tmp_path):
    """После взятия копии файл по названному пути подменили конфигом с
    `PostUp`: ставится проверенная копия, подмена до конфига не доходит."""
    src = tmp_path / "link.conf"
    src.write_text(_link_conf(), encoding="utf-8")
    evil = _link_conf().replace("[Peer]", "PostUp = touch pwn\n\n[Peer]")
    r = _join(script, tmp_path, src, swap=evil)
    assert r.returncode == 0, r.stdout + r.stderr
    installed = (tmp_path / "amneziawg" / "awglink.conf").read_text(encoding="utf-8")
    assert installed == _link_conf() and "PostUp" not in installed, "поставлен не проверенный текст"


@pytest.mark.parametrize("good", [True, False], ids=["installed", "refused"])
def test_join_leaves_no_copy_behind(script, tmp_path, good):
    """Копия с ключами линка убирается и после установки, и после отказа проверки."""
    src = tmp_path / "link.conf"
    text = _link_conf() if good else _link_conf().replace("[Peer]", "PostUp = id\n\n[Peer]")
    src.write_text(text, encoding="utf-8")
    r = _join(script, tmp_path, src)
    assert (r.returncode == 0) is good, r.stdout + r.stderr
    assert list((tmp_path / "awg-gw").glob(".conf-in.*")) == [], "копия конфига из аргумента осталась"


def test_the_copy_is_private_and_lives_in_the_root_folder(script, tmp_path):
    """Копия — в каталоге root, 0600, пока прогон идёт."""
    src = tmp_path / "link.conf"
    src.write_text(_link_conf(), encoding="utf-8")
    prog = (f'set -e\nMODE=join\nSRC_CONF="{src}"\nGW_ETC="{tmp_path / "awg-gw"}"\n' + _taken(script)
            + 'ls -l "$SRC_CONF" | cut -c1-10; printf "%s\\n" "$SRC_CONF"; cat "$SRC_CONF" > /dev/null\n')
    r = _run(prog, tmp_path)
    mode, path = r.stdout.splitlines()[:2]
    assert mode == "-rw-------", mode
    assert path.startswith(str(tmp_path / "awg-gw" / ".conf-in.")), path


def test_the_plan_takes_no_copy(script, tmp_path):
    src = tmp_path / "link.conf"
    src.write_text(_link_conf(), encoding="utf-8")
    prog = f'set -e\nMODE=plan\nSRC_CONF="{src}"\nGW_ETC="{tmp_path / "awg-gw"}"\n' + _taken(script) + \
        'printf "%s\\n" "$SRC_CONF"\n'
    r = _run(prog, tmp_path)
    assert r.stdout.strip() == str(src) and not (tmp_path / "awg-gw").exists(), r.stdout


def _link_apply(script, tmp_path, src: Path, *, swap: str | None = None):
    bin_dir, log, conf_dir, guard = _link_host(tmp_path)
    fns, mode = _link_apply_block(script)
    swap_line = "" if swap is None else f"printf '%s' '{swap}' > \"$_ORIG\"\n"
    prog = ("set -e\n" + _helpers(script)
            + f'\nMODE=link-apply\nSRC_CONF="$_ORIG"\nHOST_CONF_DIR="{conf_dir}"\nLINK_IF=awglink\n'
            f'AWG_QUICK=awg-quick\nAWG_BIN=awg\nGUARD_FILE="{guard}"\nGW_ETC="{tmp_path / "awg-gw"}"\n'
            + _taken(script) + swap_line
            + fns + f'\nallow_list_path() {{ printf "%s" "{wgconf.ALLOW_LIST}"; [ -f "{wgconf.ALLOW_LIST}" ]; }}\n'
            + mode)
    r = _run(prog, tmp_path, {"PATH": f"{bin_dir}:/usr/bin:/bin", "_ORIG": str(src), "CLIENT_SUBNET": "10.8.1.0/24",
                              "RESOLVER": "10.9.1.1", "LAN_SUBNETS": "192.168.68.0/24"})
    return r, conf_dir / "awglink.conf"


@pytest.mark.parametrize("name", NASTY[:3])
def test_link_apply_with_a_nasty_file_name_runs_nothing(script, tmp_path, name):
    src = tmp_path / name
    src.write_text(LINK, encoding="utf-8")
    r, dst = _link_apply(script, tmp_path, src)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _traces(tmp_path) == [], f"имя файла исполнилось: {_traces(tmp_path)}"
    assert dst.read_text(encoding="utf-8") == LINK
    assert list((tmp_path / "awg-gw").glob(".conf-in.*")) == [], "копия конфига из аргумента осталась"


def test_link_apply_installs_the_checked_copy_even_if_the_path_is_swapped(script, tmp_path):
    src = tmp_path / "link.next"
    src.write_text(LINK, encoding="utf-8")
    r, dst = _link_apply(script, tmp_path, src, swap=LINK.replace("[Peer]", "PostUp = touch pwn\n\n[Peer]"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert dst.read_text(encoding="utf-8") == LINK, "поставлен не проверенный текст"


def _uplink(script, tmp_path, src: Path, *, swap: str | None = None) -> tuple[subprocess.CompletedProcess, Path]:
    bin_dir = tmp_path / "bin"; bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    fake_cmd(bin_dir / "systemctl", f'echo "systemctl $*" >> "{log}"\nexit 0\n')
    fake_cmd(bin_dir / "awg-quick", f'echo "awg-quick $*" >> "{log}"\nexit 0\n')
    conf_dir = tmp_path / "amneziawg"; conf_dir.mkdir(exist_ok=True)
    start = script.index("uplink_render() {")
    fns_end = script.index('if [ "$MODE" = "link-apply" ]; then')
    block = script.index('if [ "$MODE" = "uplink" ]; then')
    end = script.index("\nfi\n", block) + 4
    swap_line = "" if swap is None else f"printf '%s' '{swap}' > \"$_ORIG\"\n"
    prog = ("set -e\n" + _helpers(script)
            + f'\nMODE=uplink\nSRC_CONF="$_ORIG"\nHOST_CONF_DIR="{conf_dir}"\nGW_ETC="{tmp_path / "awg-gw"}"\n'
            'AWG_QUICK=awg-quick\nTG_MARK=0x1\nUPLINK_TABLE=100\n'
            + _taken(script) + swap_line
            + script[start:fns_end]
            + f'\nallow_list_path() {{ printf "%s" "{wgconf.ALLOW_LIST}"; [ -f "{wgconf.ALLOW_LIST}" ]; }}\n'
            + script[block:end])
    r = _run(prog, tmp_path, {"PATH": f"{bin_dir}:/usr/bin:/bin", "_ORIG": str(src), "UPLINK_IF": "awg0"})
    return r, conf_dir / "awg0.conf"


def test_uplink_with_a_nasty_file_name_runs_nothing_and_installs_the_copy(script, tmp_path):
    src = tmp_path / NASTY[0]
    src.write_text(UPLINK, encoding="utf-8")
    r, dst = _uplink(script, tmp_path, src)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _traces(tmp_path) == []
    assert "PrivateKey = DUMMY-UPLINK-PRIVATE-KEY=" in dst.read_text(encoding="utf-8")


def test_uplink_installs_the_checked_copy_even_if_the_path_is_swapped(script, tmp_path):
    src = tmp_path / "uplink.next"
    src.write_text(UPLINK, encoding="utf-8")
    r, dst = _uplink(script, tmp_path, src, swap=UPLINK.replace("Table = off", "Table = off\nPostUp = touch pwn"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "touch pwn" not in dst.read_text(encoding="utf-8"), "поставлен не проверенный текст"


@pytest.mark.parametrize("good", [True, False], ids=["installed", "refused"])
def test_uplink_leaves_no_copy_behind(script, tmp_path, good):
    """Внутри копии — закрытый ключ и PSK аплинка: она убирается при любом
    выходе — и после установки, и после отказа проверки."""
    src = tmp_path / "uplink.next"
    src.write_text(UPLINK if good else UPLINK.replace("Table = off\n", ""), encoding="utf-8")
    r, _dst = _uplink(script, tmp_path, src)
    assert (r.returncode == 0) is good, r.stdout + r.stderr
    left = [p.name for p in (tmp_path / "awg-gw").glob(".conf-in.*")]
    assert left == [], f"копия конфига аплинка с ключами осталась в каталоге: {left}"


# ── слепки наборов ───────────────────────────────────────────────────────────
def _snap_ok(script: str) -> str:
    start = script.index("snap_ok() {")
    return script[start:script.index("\n}\n", start) + 3]


GOOD_SNAPS = {
    "timeout": ("lan_vpn4", "table inet awg_lan {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr\n\t\tflags timeout\n"
                            "\t\telements = { 1.2.3.4 timeout 1d expires 23h59m57s840ms, 5.6.7.8,\n"
                            "\t\t\t     9.9.9.9 }\n\t}\n}\n"),
    "nets": ("lan_vpn_nets4", "table inet awg_lan {\n\tset lan_vpn_nets4 {\n\t\ttype ipv4_addr\n"
                              "\t\tflags interval\n\t\tauto-merge\n"
                              "\t\telements = { 10.0.0.0/8, 1.2.3.4-1.2.3.9 }\n\t}\n}\n"),
    "empty": ("lan_vpn4", "table inet awg_lan {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr\n\t}\n}\n"),
    "multiline": ("lan_vpn4", "table inet awg_lan {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr\n\t\tsize 65535\n"
                              "\t\telements = { 1.1.1.1,\n\t\t\t     2.2.2.2,\n\t\t\t     3.3.3.3 }\n\t}\n}\n"),
}
BAD_SNAPS = {
    "flush-alone": ("lan_vpn4", "flush ruleset\n"),
    "after-semicolon": ("lan_vpn4", "table inet awg_lan {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr; flush ruleset\n"
                                    "\t}\n}\n"),
    "flush-after": ("lan_vpn4", "table inet awg_lan {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr\n"
                                "\t\telements = { 1.2.3.4 }\n\t}\n}\nflush ruleset\n"),
    "foreign-table": ("lan_vpn4", "table inet filter {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr\n\t}\n}\n"),
    "foreign-set": ("lan_vpn4", "table inet awg_lan {\n\tset other {\n\t\ttype ipv4_addr\n\t}\n}\n"),
    "open-elements": ("lan_vpn4", "table inet awg_lan {\n\tset lan_vpn4 {\n\t\telements = { 1.2.3.4,\n"),
    "include": ("lan_vpn4", 'include "/etc/shadow"\n'),
    "chain": ("lan_vpn4", "table inet awg_lan {\n\tchain input {\n\t\tdrop\n\t}\n}\n"),
    "element-command": ("lan_vpn4", "table inet awg_lan {\n\tset lan_vpn4 {\n\t\ttype ipv4_addr\n"
                                    "\t\telements = { 1.2.3.4 }; flush ruleset\n\t}\n}\n"),
}


def _snap(script, tmp_path, name: str, text: str) -> int:
    f = tmp_path / f"{name}.nft"
    f.write_text(text, encoding="utf-8")
    r = _run(f'LAN_TABLE="inet awg_lan"\n{_snap_ok(script)}\nsnap_ok "{f}" {name}\n', tmp_path)
    return r.returncode


@pytest.mark.parametrize("case", sorted(GOOD_SNAPS))
def test_a_lawful_set_listing_passes(script, tmp_path, case):
    name, text = GOOD_SNAPS[case]
    assert _snap(script, tmp_path, name, text) == 0, f"законный слепок отвергнут:\n{text}"


@pytest.mark.parametrize("case", sorted(BAD_SNAPS))
def test_a_snapshot_out_of_shape_is_refused(script, tmp_path, case):
    name, text = BAD_SNAPS[case]
    assert _snap(script, tmp_path, name, text) != 0, f"слепок не по форме принят:\n{text}"


def _snap_loop(script: str) -> str:
    start = script.index("    for _s in lan_vpn4 lan_vpn_nets4; do\n        [ -s \"$LAN_DUMP/$_s.nft\" ] || continue")
    return script[start:script.index("    done\n", start) + len("    done\n")]


def test_the_lan_step_loads_only_snapshots_in_shape_and_names_the_rest(script, tmp_path):
    """Шаг локальной сети: слепок по форме — `nft -f`, не по форме — строка
    «слепок набора … не по форме — не загружен», и nft его не видит."""
    dump = tmp_path / "dump"; dump.mkdir()
    (dump / "lan_vpn4.nft").write_text(BAD_SNAPS["flush-after"][1], encoding="utf-8")
    (dump / "lan_vpn_nets4.nft").write_text(GOOD_SNAPS["nets"][1], encoding="utf-8")
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "nft.log"
    fake_cmd(bin_dir / "nft", f'echo "nft $*" >> "{log}"\n')
    prog = ("set -e\n" + _helpers(script) + f'\nMODE=apply\nLAN_TABLE="inet awg_lan"\nLAN_DUMP="{dump}"\n'
            + _snap_ok(script) + "\n" + _snap_loop(script))
    r = _run(prog, tmp_path, {"PATH": f"{bin_dir}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert log.read_text(encoding="utf-8").splitlines() == [f"nft -f {dump}/lan_vpn_nets4.nft"], log.read_text()
    assert "слепок набора lan_vpn4 не по форме — не загружен" in r.stdout, r.stdout
