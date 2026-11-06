"""Восстановление сервера AWG (install/lib/restore.sh): хуки конфигов копии —
глазами awg-quick, каталог конфигов — только по форме и не системный.

Цена ошибки: awg-quick обрезает пробелы вокруг ключа и не смотрит на регистр —
строку `\\tPostUp = …` из копии он исполнит от root, а сравнение по тексту её
«не видело», и восстановление само поднимало интерфейс с чужим хуком.
Каталог конфигов из настроек (их пишет бот) с `/etc/modprobe.d` — файл из
копии с `install amneziawg /bin/sh -c '…'`, исполненный при следующем
`modprobe`; с пробелом или «..» — запись не туда.

Восстановление идёт настоящими функциями awg-bot.sh с подменами (как в
test_restore_safety); хуки и каталог проверяются ещё и прогоном самих функций.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from tests.botscript import flat
from tests.unit.test_cli_script import _extract_func
from tests.unit.test_restore_safety import NEW, OLD, Host, _tgz, run

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def _hooks(script, tmp_path, text: str) -> list[str]:
    f = tmp_path / "c.conf"
    f.write_text(text, encoding="utf-8")
    r = subprocess.run(["bash", "-c", _extract_func(script, "conf_hooks") + f'\nconf_hooks "{f}"\n'],
                       capture_output=True, text=True, timeout=10)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


@pytest.mark.parametrize("line, want", [
    ("PostUp = id", ["postup=id"]),
    ("\tPostUp = id", ["postup=id"]),
    ("  PostUp = id", ["postup=id"]),
    (" postup=id", ["postup=id"]),
    ("PostUp\t= id", ["postup=id"]),
    ("PREDOWN =  iptables -D x", ["predown=iptables -D x"]),
    ("# PostUp = id", []),
    ("#PostUp = id", []),
    ("PostUpX = id", []),
    ("Address = 10.8.1.1/24", []),
], ids=["plain", "tab", "spaces", "lower", "tab-before-eq", "upper", "comment", "comment-tight", "longer", "other"])
def test_hooks_are_read_the_way_awg_quick_reads_them(script, tmp_path, line, want):
    assert _hooks(script, tmp_path, f"[Interface]\n{line}\n\n[Peer]\nPublicKey = DUMMY\n") == want


def _copy_with_awg0(h: Host, awg0: bytes) -> None:
    """Копия, у которой конфиг awg0 — `awg0` (остальное — как в Host)."""
    h.plain.write_bytes(_tgz({
        "state/backup-meta.json": json.dumps({"schema": 2, "role": "main",
                                              "created_at": "2026-10-05T14:00:00+03:00"}).encode(),
        "state/bot.db": NEW["db"], "state/conf/app.yaml": NEW["app"] + f"conf_dir: {h.awg}\n".encode(),
        "state/env": NEW["env"], "awg/awg0.conf": awg0, "root/gw-awglink.conf": NEW["gw"]}))


@pytest.mark.parametrize("hook", [b"\tPostUp = touch /nonexistent-awgtst\n", b" postup=id\n",
                                  b"PostUp\t= id\n"], ids=["tab", "lower", "tab-before-eq"])
def test_a_copy_config_with_a_disguised_hook_is_laid_out_but_not_brought_up(script, tmp_path, hook):
    h = Host(tmp_path)
    _copy_with_awg0(h, NEW["awg0"] + hook)
    r = run(script, h, "--yes", str(h.src))
    assert r.returncode == 0, r.stderr
    assert "awg-quick up awg0" not in h.calls(), f"интерфейс с чужим хуком поднят восстановлением: {h.calls()}"
    assert "другие хуки" in r.stderr, r.stderr
    assert hook in (h.awg / "awg0.conf").read_bytes()


def test_a_commented_hook_is_not_a_hook_and_the_interface_comes_up(script, tmp_path):
    h = Host(tmp_path)
    _copy_with_awg0(h, NEW["awg0"] + b"# PostUp = id\n")
    r = run(script, h, "--yes", str(h.src))
    assert r.returncode == 0, r.stderr
    assert "другие хуки" not in r.stderr, r.stderr


# ── каталог конфигов AWG ─────────────────────────────────────────────────────
def _dir(script, tmp_path, value: str) -> subprocess.CompletedProcess:
    conf = tmp_path / "c"; conf.mkdir(exist_ok=True)
    (conf / "app.yaml").write_text(f'awg:\n  conf_dir: "{value}"\ngateway:\n  conf_dir: "/x"\n', encoding="utf-8")
    prog = "\n".join(['die() { echo "DIE $*" >&2; exit 1; }', f'CONF_DIR="{conf}"',
                      _extract_func(script, "yaml_get"), _extract_func(script, "awg_conf_dir"), "awg_conf_dir"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize("value", ["/etc/amnezia/amneziawg", "/etc/wireguard", "/etc/wireguard/x",
                                   "/var/lib/awg/conf.d", "/opt/awg_2/x-y.z"])
def test_lawful_config_folders_pass(script, tmp_path, value):
    r = _dir(script, tmp_path, value)
    assert r.returncode == 0 and r.stdout == value, r.stdout + r.stderr


@pytest.mark.parametrize("value", ["/etc/modprobe.d", "/etc", "/etc/systemd/system", "/usr/lib/x", "/root",
                                   "/root/.ssh", "/boot/x", "/lib/modules", "/bin", "/proc/x", "/sys/x", "/dev/x",
                                   "/etc/amnezia/../modprobe.d", "/etc/amnezia/a b", "etc/amnezia",
                                   "/etc/amnezia/$(id)", "/etc/amnezia;x"])
def test_system_folders_and_paths_out_of_shape_are_refused(script, tmp_path, value):
    r = _dir(script, tmp_path, value)
    assert r.returncode != 0 and "DIE awg.conf_dir" in r.stderr, (value, r.stdout, r.stderr)


@pytest.mark.parametrize("value", ["/etc/modprobe.d", "/etc/amnezia/a b"])
def test_a_restore_with_such_a_folder_changes_nothing(script, tmp_path, value):
    """Отказ — до остановки сервиса: живые файлы прежние, сервис не трогали."""
    h = Host(tmp_path)
    app = h.conf / "app.yaml"
    app.write_bytes(b"".join(x for x in app.read_bytes().splitlines(True) if not x.startswith(b"conf_dir:"))
                    + f'conf_dir: "{value}"\n'.encode())
    r = run(script, h, "--yes", str(h.src))
    assert r.returncode != 0, r.stdout + r.stderr
    assert "каталог конфигов AWG в настройках не по форме — ничего не изменилось" in r.stderr, r.stderr
    assert {k: v for k, v in h.live().items() if k != "app"} == {k: v for k, v in OLD.items() if k != "app"}
    assert "systemctl stop awg-bot" not in h.calls(), h.calls()
