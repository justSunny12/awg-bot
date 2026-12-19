"""Пользователи частей (install/lib/parts.sh `parts_users`): агент и бот — системные, каждый со своей
группой, без входа и без своего каталога; стоящий не трогается; не завёлся — отказ до юнитов. На шлюзе —
только агент: своего бота у шлюза нет.

`getent`, `useradd`, `userdel`, `usermod`, `gpasswd` — подставные программы с журналом вызовов
(первыми в PATH): ни одна настоящая учётная запись машины прогона не трогается.

Цена ошибки: бот, включённый в группу агента, читал бы его базу; пользователь со входом или с
своим каталогом — лишняя дверь на хост; установка, не заметившая отказа useradd, писала бы
юниты для пользователя, которого нет, и части крутили бы отказ запуска.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, fake_cmd, flat, sh_func

pytestmark = pytest.mark.unit

AGENT_USER = core_value("AGENT_USER")
BOT_USER = core_value("BOT_USER")
FLAGS = ["--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin"]


def _run(tmp_path: Path, *, have: tuple[str, ...] = (), refuse: str = "", after: str = "",
         role: str = "server") -> tuple[subprocess.CompletedProcess, list[str]]:
    """parts_users роли `role` с учётными записями `have`; useradd отказывает на имени `refuse`; `after` —
    строки оболочки следом (что было бы дальше в установке)."""
    bin_dir = tmp_path / "bin"; bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    fake_cmd(bin_dir / "getent", f'echo "getent $*" >> "{log}"\n'
             f'case " {" ".join(have)} " in *" $2 "*) echo "$2:x:990:990::/nonexistent:/usr/sbin/nologin"; exit 0 ;; esac\n'
             'exit 2\n')
    fake_cmd(bin_dir / "useradd", f'echo "useradd $*" >> "{log}"\n'
             f'for a in "$@"; do last="$a"; done; [ "$last" = "{refuse}" ] && exit 9; exit 0\n')
    for name in ("userdel", "usermod", "gpasswd"):
        fake_cmd(bin_dir / name, f'echo "{name} $*" >> "{log}"\nexit 0\n')
    prog = "\n".join([
        "set -euo pipefail", f'AGENT_USER="{AGENT_USER}"; BOT_USER="{BOT_USER}"',
        'die() { echo "DIE $*" >&2; exit 1; }; log() { :; }',
        sh_func(flat(), "parts_users"), f"parts_users {role}", after])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


def test_missing_users_are_made_system_users_with_their_own_group_and_no_login(tmp_path):
    r, calls = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    made = [c.split()[1:] for c in calls if c.startswith("useradd ")]
    assert made == [FLAGS + [AGENT_USER], FLAGS + [BOT_USER]], calls


def test_the_gateway_gets_only_the_agent_user(tmp_path):
    """Учётная запись с именем бота на шлюзе продукту не нужна и не его дело: ни заведения, ни вопроса о ней."""
    r, calls = _run(tmp_path, role="gateway")
    assert r.returncode == 0, r.stderr
    assert [c.split()[-1] for c in calls if c.startswith("useradd ")] == [AGENT_USER], calls
    assert not [c for c in calls if BOT_USER in c.split()], calls


def test_users_that_are_there_are_not_touched(tmp_path):
    r, calls = _run(tmp_path, have=(AGENT_USER, BOT_USER))
    assert r.returncode == 0, r.stderr
    assert [c for c in calls if not c.startswith("getent ")] == [], calls


def test_only_the_missing_one_is_made(tmp_path):
    r, calls = _run(tmp_path, have=(AGENT_USER,))
    assert r.returncode == 0, r.stderr
    assert [c.split()[-1] for c in calls if c.startswith("useradd ")] == [BOT_USER], calls


def test_no_user_is_put_into_a_group_of_another(tmp_path):
    """Группы правятся только строкой юнита агента: ни usermod, ни gpasswd, ни флага группы."""
    _, calls = _run(tmp_path)
    assert not [c for c in calls if c.startswith(("usermod", "gpasswd"))], calls
    assert not [c for c in calls if c.startswith("useradd") and (" -G" in c or " --groups" in c or " -g " in c)]


@pytest.mark.parametrize("who", [AGENT_USER, BOT_USER])
def test_a_refused_useradd_stops_the_install_before_any_unit(tmp_path, who):
    r, calls = _run(tmp_path, refuse=who, after='echo UNITS_WRITTEN')
    assert r.returncode != 0 and "DIE" in r.stderr and who in r.stderr, r.stderr
    assert "UNITS_WRITTEN" not in r.stdout
