"""До переключения: настоящая часть установщика над временным корнем; система, 4.2.0 и программа переноса — подставные.

Цена ошибки: отказ, после которого от 4.2.0 что-то изменилось или осталось полсборки; вопрос, заданный раньше сверки.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import get_args

import pytest

from awgbot.upgrade42.admission import common, frame
from awgbot.upgrade42.source import host
from tests5.kit.arch import ROOT
from tests5.kit.shell import brew_tool, fake_cmd, flat, sh_func
from tests5.kit.shkit import rewrite

LIB = ROOT / "install" / "lib"
U42 = "/var/lib/awg-u42"
COPIES = "/var/lib/awg-bot/backups"
CODE = "/opt/awg-bot/.u42-code"
ASKED = "units listen addr resolv"

# ответ программы — файлом ans/<слово>: первая строка — код выхода, прочее — её вывод; нет файла — да
PROGRAM = '''
S="{state}"
case "$*" in
    "-m venv "*)  echo venv >> "$S/steps"; [ ! -e "$S/no-venv" ] || exit 1
                  mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; cp "$0.body" "$3/bin/python.body"; exit ;;
    "-m pip "*)   echo "pip $*" >> "$S/pip"; [ ! -e "$S/no-pip" ] || exit 1
                  [ ! -e "$S/bad-hash" ] || {{ echo "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES" >&2; exit 1; }}; exit 0 ;;
    "-I -m compileall "*) echo "$0 $*" >> "$S/bytecode"; exit ;;
esac
shift 3; echo "$1" >> "$S/steps"; echo "$0 $PWD $*" >> "$S/asked"
if [ "$1" = move ]; then mkdir -p "$3"; echo "REPORT" > "$3/report.txt"; echo "slot_1=1" > "$3/counts"; fi
if [ -e "$S/ans/$1" ]; then tail -n +2 "$S/ans/$1"; echo "Broken: run.py:7" >&2; exit "$(head -n 1 "$S/ans/$1")"; fi
[ "$1" != inspect ] || printf 'ROLE=%s\\nAWG_DIR=/etc/amnezia/amneziawg\\n' "$(cat "$S/role")"
'''
SYSTEMCTL = '''
S="{state}"; echo "$*" >> "$S/systemctl"
case "$1" in
    show) echo UNITS ;;
    is-active) [ "$2" != --quiet ] || shift; [ -e "$S/up/$2" ] && echo active || {{ echo inactive; exit 3; }} ;;
    start) [ -e "$S/no-return" ] || rm -f "{root}{u42}/armed" ;;
esac
'''
BACKUP = '''
S="{state}"; echo backup >> "$S/steps"
[ ! -e "$S/no-backup" ] || {{ printf '\\033[0;31m[awg-bot:ОШИБКА]\\033[0m no phrase\\n' >&2; exit 1; }}
for n in $(cat "$S/copies"); do printf 'new' > "{root}{copies}/awg-bot-backup-main-$n.tgz.enc"; done
'''
HARNESS = '''
set -euo pipefail
INSTALL_DIR="{root}/opt/awg-bot"; DATA_DIR="{root}/var/lib/awg-bot"; SELF_LINK="{root}/usr/local/bin/awg-bot"
SELF_DIR="{src}"; PYBIN="{bin}/python3.12"
log() {{ echo "LOG $*"; }}; die() {{ echo "DIE $*"; exit 1; }}; require_root() {{ :; }}
tty_here() {{ [[ ! -e "{state}/no-tty" ]]; }}
confirm() {{ echo "ASK $1"; echo ask >> "{state}/steps"; [[ -e "{state}/yes" ]]; }}
for f in ensure_python ensure_venv_ready ensure_resolver_sets ensure_time_sync; do eval "$f() {{ echo $f >> '{state}/needs'; }}"; done
ensure_fw_tools() {{ echo "ensure_fw_tools $1" >> "{state}/needs"; [[ ! -e "{state}/no-nft" ]] || die "no nft"; }}
{venv_path_ok}
. "{lib}/upgrade42.sh"
install_role() {{ cat "{state}/new-role" 2>/dev/null; }}
_u42_after() {{ echo "AFTER $U42_ROLE"; }}
u42_prepare
echo "READY $U42_ROLE $U42_AWG $U42_ENV $U42_COPY"
'''


class Box:
    def __init__(self, tmp: Path, role: str = "server") -> None:
        tmp = Path(os.path.realpath(tmp))
        self.root, self.state, self.bin, self.lib, self.src = (tmp / n for n in ("fs", "state", "bin", "lib", "src"))
        for d in (self.state / "up", self.state / "ans", self.bin, self.lib, self.src / "awgbot"):
            d.mkdir(parents=True)
        for name in ("bash", "flock"):
            (self.bin / name).symlink_to(brew_tool(name) or f"/usr/bin/{name}")
        fake = {"state": self.state, "root": self.root, "u42": U42, "copies": COPIES}
        fake_cmd(self.bin / "systemctl", SYSTEMCTL.format(**fake))
        fake_cmd(self.bin / "ss", "echo LISTEN\n")
        fake_cmd(self.bin / "ip", "echo ADDR\n")
        fake_cmd(self.bin / "chown", f'echo "$*" >> "{self.state}/chown"\n')
        fake_cmd(self.bin / "dnsmasq", "exit 0\n")
        fake_cmd(self.bin / "python3.12", PROGRAM.format(**fake))
        self.put("/opt/awg-bot/awg-bot.sh", "4.2.0")
        (self.at("/opt/awg-bot/.venvs/old/bin")).mkdir(parents=True)
        fake_cmd(self.at("/opt/awg-bot/.venvs/old/bin/python"), PROGRAM.format(**fake))
        self.at("/opt/awg-bot/venv").symlink_to(".venvs/old")
        self.at("/usr/local/bin").mkdir(parents=True)
        fake_cmd(self.at("/usr/local/bin/awg-bot"), BACKUP.format(**fake))
        self.put(f"{COPIES}/awg-bot-backup-main-1.tgz.enc", "old")
        self.put("/var/lib/awg-bot/bot.db", "base")
        self.put("/etc/resolv.conf", "nameserver 192.0.2.53\n")
        (self.src / "awg-bot.sh").write_text("5.0.0")
        (self.src / "requirements.txt").write_text("x")
        (self.src / "requirements.lock").write_text("x")
        (self.src / "awgbot" / "__version__.py").write_text('__version__ = "5.0.0"\n')
        self.say("role", role)
        self.say("copies", "2")
        self.say("yes")
        (self.state / "up" / "awg-bot.service").touch()
        for name in ("upgrade42.sh", "upgrade42-prev.sh", "upgrade42-back.sh"):
            (self.lib / name).write_text(rewrite((LIB / name).read_text(encoding="utf-8"), self.root), encoding="utf-8")

    def at(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def put(self, path: str, text: str) -> None:
        self.at(path).parent.mkdir(parents=True, exist_ok=True)
        self.at(path).write_text(text, encoding="utf-8")

    def say(self, name: str, text: str = "") -> None:
        (self.state / name).write_text(text, encoding="utf-8")

    def read(self, name: str) -> list[str]:
        at = self.state / name
        return at.read_text().replace(str(self.root), "").splitlines() if at.exists() else []

    def bash(self, text: str) -> subprocess.CompletedProcess[str]:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "en_US.UTF-8" if os.uname().sysname == "Darwin" else "C.UTF-8"}
        return subprocess.run([str(self.bin / "bash"), "-c", text], env=env, capture_output=True, text=True, timeout=60)

    def run(self) -> tuple[int, str]:
        cli = flat()                                # байт-код — частью install/lib/updenv.sh
        own = "\n".join(sh_func(cli, n) for n in ("venv_path_ok", "venv_build_next", "venv_mark", "code_bytecode"))
        got = self.bash(HARNESS.format(root=self.root, src=self.src, bin=self.bin, state=self.state, lib=self.lib, venv_path_ok=own))
        assert "unbound" not in got.stderr and "not found" not in got.stderr, got.stderr
        return got.returncode, got.stdout.replace(str(self.root), "")

    def tree(self) -> dict[str, str]:
        """Всё под корнем, кроме самого каталога переноса и резервных копий."""
        return {n: os.readlink(p) if p.is_symlink() else "" if p.is_dir() else p.read_text()
                for p in sorted(self.root.rglob("*")) if not (n := f"/{p.relative_to(self.root)}").startswith((U42, COPIES, "/var/backups"))}

    def left(self) -> list[str]:
        return sorted(p.name for p in self.at(U42).iterdir())


@pytest.fixture
def box(tmp_path) -> Box:
    return Box(tmp_path)


def _refused(box: Box, word: str) -> str:
    """Отказ: 4.2.0 прежняя, собранного рядом нет, о готовности и не сказано."""
    was = box.tree()
    rc, out = box.run()
    assert rc == 1 and word in out and "READY" not in out, out
    assert box.tree() == was
    assert box.left() == ["lock"], "от попытки остаётся только замок"
    return out


def test_everything_lies_ready_beside_the_working_4_2_0(box):
    was = box.tree()
    rc, out = box.run()
    assert rc == 0, out
    assert box.read("steps") == ["inspect", "backup", "venv", "move", "verify", "ask"], "вопрос — после сверки"
    now = box.tree()
    assert {k: v for k, v in now.items() if k in was} == was, "файлы 4.2.0 не менялись"
    venv = box.at(f"{U42}/env").read_text().strip().replace(str(box.root), "")
    assert not [k for k in now if k not in was and not k.startswith((venv, CODE))]
    assert box.at(f"{CODE}/awg-bot.sh").read_text() == "5.0.0" and box.read("chown") == [f"-R root:root {CODE}"]
    assert box.at(f"{U42}/counts").read_text() == "slot_1=1\n"
    copy = re.search(rf"READY server /etc/amnezia/amneziawg {re.escape(venv)} (/var/backups/awg-bot-4\.2-\d{{8}}-\d{{6}}\.tgz\.enc)\n", out)
    assert copy and box.at(copy[1]).read_text() == "new" and box.at(copy[1]).stat().st_mode & 0o777 == 0o600
    assert box.at(U42).stat().st_mode & 0o777 == 0o700


def test_each_step_of_the_program_is_run_by_its_own_python(box):
    """Окружения 5.0.0 до допуска ещё нет, а сборку и сверку ведёт только оно."""
    box.run()
    venv = box.at(f"{U42}/env").read_text().strip().replace(str(box.root), "")
    src = str(box.src)
    assert box.read("asked") == [f"/opt/awg-bot/venv/bin/python {src} inspect --facts {U42}/facts",
                                 f"{venv}/bin/python {CODE} move --out {U42}/stage",
                                 f"{venv}/bin/python {CODE} verify --out {U42}/stage"]
    assert box.read("pip") == [f"pip -m pip install --quiet --no-cache-dir --timeout 10 --retries 1 --require-hashes --only-binary=:all: "
                               f"-r {CODE}/requirements.lock"], "библиотеки — по перечню новой версии, одним вызовом"


def test_the_bytecode_of_5_0_0_is_made_by_its_own_python_for_the_install_path(box):
    """Байт-код 5.0.0 — рядом с работающей 4.2.0, интерпретатором окружения 5.0.0 и под путь установки:
    код переезжает туда переименованием, и модули агента и бота не компилируются на каждом старте."""
    rc, out = box.run()
    assert rc == 0, out
    venv = box.at(f"{U42}/env").read_text().strip().replace(str(box.root), "")
    assert box.read("bytecode") == [f"{venv}/bin/python -I -m compileall -q --invalidation-mode checked-hash "
                                    f"-d /opt/awg-bot/awgbot {CODE}/awgbot"]


def test_the_system_is_asked_what_the_admission_reads(box):
    box.run()
    assert sorted(p.name for p in box.at(f"{U42}/facts").iterdir()) == sorted(ASKED.split())
    asked = next(x for x in box.read("systemctl") if x.startswith("show ")).split()
    assert set(asked[2].split(",")) == host._FIELDS | {"MainPID"}
    assert set(asked[asked.index("--") + 1:]) == set(common.UNITS)


def test_behind_the_stub_the_real_servers_are_told(box):
    box.put("/etc/resolv.conf", "nameserver 127.0.0.53\n")
    box.put("/run/systemd/resolve/resolv.conf", "nameserver 192.0.2.9\n")
    box.run()
    assert box.at(f"{U42}/facts/resolv").read_text() == "nameserver 127.0.0.53\nnameserver 192.0.2.9\n"


@pytest.mark.parametrize("name, file", [("systemctl", "units"), ("ss", "listen"), ("ip", "addr")])
def test_no_answer_of_the_system_is_not_an_empty_answer(box, name, file):
    fake_cmd(box.bin / name, "echo half; exit 1\n")
    box.run()
    assert not box.at(f"{U42}/facts/{file}").exists() and box.read("steps")[0] == "inspect"


def test_a_gateway_has_no_copy_to_make(tmp_path):
    box = Box(tmp_path, "gateway")
    rc, out = box.run()
    assert rc == 0 and "backup" not in box.read("steps") and not box.at("/var/backups").exists(), out
    assert "ensure_fw_tools gateway" in box.read("needs") and "Резервная копия" not in out
    assert "ensure_time_sync" in box.read("needs"), "перенесённый хост остался бы без проверки часов"


@pytest.mark.parametrize("step", ["inspect", "move", "verify"])
def test_a_refusal_at_any_step_leaves_4_2_0_alone(box, step):
    box.say(f"ans/{step}", "3\nREFUSE=unknown\nWHAT=table:x\nWHAT=key:y\nHIDDEN=2\nMORE=1\n")
    out = _refused(box, "table:x, key:y (ещё 2)")
    assert "всего их 2" in out and "ask" not in box.read("steps") and box.read("steps")[-1] == step


def test_a_broken_program_is_a_refusal_with_its_place(box):
    box.say("ans/inspect", "1\n")
    assert "Broken: run.py:7" in _refused(box, "код 1")


def test_the_words_of_4_2_0_about_its_copy_are_told_clean(box):
    box.say("no-backup")
    assert "копию: no phrase\n" in _refused(box, "копию")
    assert "venv" not in box.read("steps")


@pytest.mark.parametrize("copies", ["", "2 3"])
def test_a_copy_that_cannot_be_told_is_a_refusal(box, copies):
    box.say("copies", copies)
    _refused(box, "копию прежней версии не узнать")


def test_an_empty_copy_is_a_refusal(box):
    fake_cmd(box.at("/usr/local/bin/awg-bot"), f': > "{box.at(COPIES)}/awg-bot-backup-main-2.tgz.enc"\n')
    _refused(box, "копию прежней версии не узнать")


@pytest.mark.parametrize("what, word", [("no-venv", "окружение Python"), ("no-pip", "проверьте доступ к PyPI"),
                                        ("bad-hash", "не сошёлся с перечнем выпуска"), ("no-nft", "no nft")])
def test_what_is_missing_is_found_while_4_2_0_works(box, what, word):
    box.say(what)
    _refused(box, word)


def test_no_means_nothing_happened(box):
    was = box.tree()
    (box.state / "yes").unlink()
    rc, out = box.run()
    assert rc == 0 and "отмена" in out and "READY" not in out
    assert box.tree() == was and box.left() == ["lock"]


def test_without_a_terminal_nothing_starts(box):
    box.say("no-tty")
    was = box.tree()
    rc, out = box.run()
    assert rc == 1 and "терминал" in out and box.tree() == was and not box.at(U42).exists()


def test_a_second_run_does_not_touch_the_first(box):
    box.put(f"{U42}/lock", "")
    box.put(f"{U42}/stage/mine", "x")
    held = subprocess.Popen([str(box.bin / "flock"), str(box.at(f"{U42}/lock")), "cat"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert held.stdin and held.stdout
        held.stdin.write(b"x\n")
        held.stdin.flush()
        held.stdout.readline()                                    # замок взят
        rc, out = box.run()
    finally:
        held.communicate()
    assert rc == 1 and "уже запущен" in out and box.at(f"{U42}/stage/mine").exists()


def test_what_a_killed_run_left_is_taken_away_first(box):
    venv = "/opt/awg-bot/.venvs/killed"
    box.put(f"{venv}/bin/python", "x")
    box.put(f"{CODE}/old.txt", "x")
    box.put(f"{U42}/env", f"{box.at(venv)}\n")
    assert box.run()[0] == 0
    assert not box.at(venv).exists() and not box.at(f"{CODE}/old.txt").exists()


@pytest.mark.parametrize("path", ["/opt/awg-bot/.venvs/old", "/opt/awg-bot/venv", "/var/lib/awg-bot", ""])
def test_only_its_own_environment_is_taken_away(box, path):
    was = box.tree()
    box.put(f"{U42}/env", f"{box.at(path) if path else ''}\n")
    assert box.run()[0] == 0
    assert {k: v for k, v in box.tree().items() if k in was} == was


@pytest.mark.parametrize("stuck, word", [(False, "ещё раз"), (True, "не возвращена")])
def test_a_torn_switch_is_returned_before_anything_else(box, stuck, word):
    box.put(f"{U42}/armed", "")
    box.put(f"{U42}/prev/files.tar", "x")
    if stuck:
        box.say("no-return")
    rc, out = box.run()
    assert rc == 1 and word in out and "start awg-u42-back.service" in box.read("systemctl") and not box.read("steps")
    assert box.at(f"{U42}/prev/files.tar").exists(), "дубль убирает следующий запуск, когда 4.2.0 работает"


@pytest.mark.parametrize("works", [True, False])
def test_the_old_double_goes_only_when_4_2_0_works(box, works):
    box.put(f"{U42}/prev/files.tar", "x")
    if not works:
        (box.state / "up" / "awg-bot.service").unlink()
    box.run()
    assert box.at(f"{U42}/prev/files.tar").exists() is not works


@pytest.mark.parametrize("sign, word", [("switch", "уже идёт"), ("commit", "удачным")])
def test_a_switch_that_runs_or_is_done_is_not_prepared_anew(box, sign, word):
    if sign == "switch":
        (box.state / "up" / "awg-u42-switch.service").touch()
    else:
        box.put(f"{U42}/COMMIT", "")
    box.put(f"{U42}/stage/mine", "x")
    rc, out = box.run()
    assert rc == 1 and word in out and box.at(f"{U42}/stage/mine").exists() and not box.read("steps")


@pytest.mark.parametrize("left", ["armed", "prev/files.tar"])
@pytest.mark.parametrize("role", ["gateway", ""])
def test_a_torn_cleaning_after_success_is_finished_and_nothing_else(box, left, role):
    """Удача с неубранным — не «стоит прежняя версия»; её признак — роль в настройках 5.0.0."""
    box.put(f"{U42}/COMMIT", "")
    box.put(f"{U42}/{left}", "x")
    box.put(f"{U42}/report.txt", "REPORT\n")
    if role:
        box.say("new-role", role)
    rc, out = box.run()
    assert not box.read("steps") and "start awg-u42-back" not in box.read("systemctl")
    if role:
        assert rc == 0 and f"AFTER {role}" in out and out.index("AFTER") < out.index("REPORT")
    else:
        assert rc == 1 and "удачным" in out and "AFTER" not in out


def test_the_plan_tells_the_report_and_the_warnings(box):
    box.say("ans/inspect", "0\nROLE=server\nAWG_DIR=/etc/a\nWARN=slot_update 2 3\nWARN=ssh_closed\n")
    rc, out = box.run()
    before = out.partition("ASK ")[0]
    assert rc == 0 and "REPORT" in before and "шлюз 2, 3 " in before and "ssh_closed" not in before and "ASK Переключить на v5.0.0?" in out


def test_every_code_has_its_own_words(box):
    """Код без слов человек прочёл бы как поломку."""
    text = f'. "{box.lib}/upgrade42.sh"\nfor c in {" ".join(get_args(frame.Code))}; do _u42_words "$c" 0 NAME; echo; done'
    said = box.bash(text).stdout.splitlines()
    assert len(said) == len(set(said)) == len(get_args(frame.Code)) and not [x for x in said if "по причине" in x]
    plan = (LIB / "upgrade42.sh").read_text(encoding="utf-8")
    assert not [w for w in get_args(frame.Warned) if not re.search(rf"^ +{w}(\\ )?\*\)", plan, re.M)]


@pytest.mark.parametrize("code, names, word", [
    ("join", "gw_join_3", "шлюза (слот 3)"), ("join", "/etc/awg-gw/join.json", "шлюза —"), ("iface", "device:5 slot:2", "устройство 5, слот 2"),
    ("iface", "peer:awg0/AbCdEfGh", "пир awg0/AbCdEfGh — исправьте и повторите\nПиру нужен один адрес /32"),
    ("iface", "link:vpnlink", "линк vpnlink — исправьте и повторите\nИмя линка шлюза в 5.0.0 начинается с awglink"),
    ("recovery", "started", "запустили снова посреди переноса"), ("recovery", "awg-bot.service", "работает не полностью (awg-bot.service)"),
    ("restore", "running", "идёт восстановление"), ("restore", "/x.restore-old", "не доведено (осталось: /x.restore-old)")])
def test_names_are_told_in_words(box, code, names, word):
    assert word in box.bash(f'. "{box.lib}/upgrade42.sh"\n_u42_words {code} 0 {names}').stdout
