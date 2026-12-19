"""Каталоги частей (install/lib/parts.sh `parts_dirs`): владельцы и режимы каталогов настроек и данных
агента и бота; содержимое каталогов части — её пользователю. На шлюзе каталогов бота нет.

Каталоги — настоящие, во временном корне (режимы проверяются на диске); `chown` и `getent` —
подставные с журналом: сменить владельца на машине прогона нельзя, а журнал говорит, кому что
отдано.

Цена ошибки: каталог данных агента, открытый пользователю бота, — бот читает базу мимо правил
доступа; каталог настроек 0700 — агент и бот до своих каталогов не доходят; файл, положенный root
в каталог агента, без смены владельца — агент его не прочтёт.
"""
from __future__ import annotations

import stat
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, etc_globals, fake_cmd, find_as_root, flat, sh_func

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_USER")
BOT = core_value("BOT_USER")


class _Root:
    def __init__(self, tmp_path: Path, *, users: tuple[str, ...] = (AGENT, BOT)) -> None:
        self.tmp = tmp_path
        self.etc = tmp_path / "etc" / "awg-bot"
        self.data = tmp_path / core_value("DATA_DIR").lstrip("/")
        self.bot_data = tmp_path / core_value("BOT_DATA_DIR").lstrip("/")
        self.log = tmp_path / "calls.log"
        self.bin = tmp_path / "bin"; self.bin.mkdir()
        fake_cmd(self.bin / "getent", f'case " {" ".join(users)} " in *" $2 "*) '
                 'echo "$2:x:990:990::/nonexistent:/usr/sbin/nologin"; exit 0 ;; esac\nexit 2\n')
        fake_cmd(self.bin / "chown", f'echo "chown $*" >> "{self.log}"\nexit 0\n')
        find_as_root(self.bin)                 # файлы теста для find — файлы root

    def run(self, role: str = "server") -> subprocess.CompletedProcess:
        prog = "\n".join([
            "set -euo pipefail", etc_globals(self.tmp, etc=self.etc),
            f'DATA_DIR="{self.data}"; BOT_DATA_DIR="{self.bot_data}"; AGENT_USER="{AGENT}"; BOT_USER="{BOT}"',
            'die() { echo "DIE $*" >&2; exit 1; }',
            sh_func(flat(), "parts_dirs"), sh_func(flat(), "parts_owners"), sh_func(flat(), "parts_give"),
            'warn() { echo "WARN $*" >&2; }', f"parts_dirs {role}"])
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                              env={"PATH": f"{self.bin}:/usr/bin:/bin"})

    def chowns(self) -> list[tuple[str, list[str]]]:
        out = []
        for line in (self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []):
            words = [w for w in line.split()[1:] if not w.startswith("-")]
            out.append((words[0], words[1:]))
        return out

    def owner_of(self, path: Path) -> list[str]:
        """Кому отдан путь: прямо или рекурсивной сменой каталога над ним."""
        got = []
        for line in (self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []):
            words = line.split()[1:]
            flags = [w for w in words if w.startswith("-")]
            who, *paths = [w for w in words if not w.startswith("-")]
            for p in paths:
                if str(path) == p or ("-R" in flags and str(path).startswith(p + "/")):
                    got.append(who)
        return got


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


@pytest.fixture
def laid(tmp_path) -> _Root:
    root = _Root(tmp_path)
    r = root.run()
    assert r.returncode == 0, r.stderr
    return root


def test_the_settings_folder_lets_the_parts_pass_without_listing(laid):
    assert _mode(laid.etc) == 0o711 and laid.owner_of(laid.etc) == ["root:root"]


def test_the_host_service_folder_stays_root_only(laid):
    core = laid.etc / "core"
    assert _mode(core) == 0o700 and laid.owner_of(core) == ["root:root"]


@pytest.mark.parametrize("rel, user", [("agent", AGENT), ("bot", BOT)])
def test_each_part_owns_its_settings_folder(laid, rel, user):
    path = laid.etc / rel
    assert _mode(path) == 0o700 and laid.owner_of(path) == [f"{user}:{user}"], laid.chowns()


def test_the_agent_owns_its_data_and_the_bot_its_own(laid):
    assert _mode(laid.data) == 0o700 and laid.owner_of(laid.data) == [f"{AGENT}:{AGENT}"], laid.chowns()
    assert _mode(laid.bot_data) == 0o700 and laid.owner_of(laid.bot_data) == [f"{BOT}:{BOT}"], laid.chowns()


def test_the_bot_gets_no_right_to_the_agent_data(laid):
    """Ни одной смены владельца каталога данных агента или его содержимого в пользу бота, режим —
    только владельцу."""
    for who, paths in laid.chowns():
        if who.startswith(BOT):
            assert all(p != str(laid.data) and not p.startswith(f"{laid.data}/") for p in paths), (who, paths)
    assert _mode(laid.data) & 0o077 == 0


def test_what_root_put_into_a_part_goes_to_the_part(tmp_path):
    """Файлы, положенные root в каталоги частей (досев, возврат снимка, метки), — владельцу части
    вглубь. Меток, которые пишет и читает только установщик, в каталоге агента нет (они в каталоге
    службы хоста): прежние, оставшиеся там, тоже уходят агенту — root их больше не читает."""
    root = _Root(tmp_path)
    (root.etc / "agent" / "sub").mkdir(parents=True)
    (root.etc / "agent" / "sub" / "network.yaml").write_text("# DUMMY\n", encoding="utf-8")
    root.data.mkdir(parents=True)
    for name in ("bot.db", "installed-digest", ".fresh-install", "update-post", "update-running"):
        (root.data / name).write_text("DUMMY\n", encoding="utf-8")
    r = root.run()
    assert r.returncode == 0, r.stderr
    assert root.owner_of(root.etc / "agent" / "sub" / "network.yaml") == [f"{AGENT}:{AGENT}"]
    for name in ("bot.db", "installed-digest", ".fresh-install", "update-post", "update-running"):
        assert root.owner_of(root.data / name) == [f"{AGENT}:{AGENT}"], (name, root.chowns())
    assert all("-h" in ln.split() for ln in root.log.read_text(encoding="utf-8").splitlines()
               if ln.split()[1:2] != ["root:root"]), "ссылки внутри каталога части проходятся насквозь"


def test_the_gateway_gets_no_bot_folders_and_needs_no_bot_user(tmp_path):
    root = _Root(tmp_path, users=(AGENT,))
    r = root.run("gateway")
    assert r.returncode == 0, r.stderr
    assert not (root.etc / "bot").exists() and not root.bot_data.exists()
    for path, mode in ((root.etc, 0o711), (root.etc / "core", 0o700), (root.etc / "agent", 0o700), (root.data, 0o700)):
        assert _mode(path) == mode, path
    for path in (root.etc / "agent", root.data):
        assert root.owner_of(path) == [f"{AGENT}:{AGENT}"], root.chowns()


@pytest.mark.parametrize("missing", [AGENT, BOT])
def test_without_a_part_user_nothing_is_laid_out(tmp_path, missing):
    root = _Root(tmp_path, users=tuple(u for u in (AGENT, BOT) if u != missing))
    r = root.run()
    assert r.returncode != 0 and "DIE" in r.stderr and missing in r.stderr, r.stderr
    assert not root.etc.exists() and root.chowns() == []
