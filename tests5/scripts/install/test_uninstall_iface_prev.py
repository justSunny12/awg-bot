"""Снятие установки (`awg-bot uninstall`, хвост `cmd_post_uninstall`) перед удалением состояния службы хоста
выносит прежние файлы конфигов интерфейсов, принятых под управление (`iface-prev/*.conf`), в каталог в /root —
0700, файлы 0600 — и называет его строкой. Файлов нет — молча. Вынести не вышло — они остаются на месте, а
остальное состояние уходит.

Цена ошибки: интерфейс остаётся с файлом, который собрал бот, а прежний файл администратора (его хуки и строки,
закрытый ключ) пропадает вместе с состоянием без единого слова.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import core_globals
from tests5.scripts._parts import CLI, _func, _Host, _post, _rooted

pytestmark = pytest.mark.unit

PREV = "/var/lib/awg-core/iface-prev"
TEXT = "[Interface]\nPrivateKey = DUMMY\nPostUp = DUMMY hook of the administrator\n"


def _plant(h: _Host) -> None:
    for n in ("awg0", "awg1"):
        h.put(f"{PREV}/{n}.conf", TEXT + n).chmod(0o644)
    h.put(f"{PREV}/awg0.json", "{}")
    h.put("/var/lib/awg-core/lists/drop.txt", "DUMMY\n")


def _saved(h: _Host) -> list:
    return sorted((h.root / "root").glob("awg-bot-iface-prev.*"))


def test_the_previous_configs_are_moved_out_with_0600_and_named(tmp_path):
    h = _Host(tmp_path)
    _plant(h)
    (h.root / "root").mkdir()
    r = _post(h)
    assert r.returncode == 0, r.stdout + r.stderr
    saved = _saved(h)
    assert len(saved) == 1 and saved[0].stat().st_mode & 0o777 == 0o700
    assert sorted(p.name for p in saved[0].iterdir()) == ["awg0.conf", "awg1.conf"]
    for n in ("awg0", "awg1"):
        f = saved[0] / f"{n}.conf"
        assert f.read_text(encoding="utf-8") == TEXT + n and f.stat().st_mode & 0o777 == 0o600
    said = [ln for ln in r.stdout.splitlines() if ln.startswith("WARN") and str(saved[0]) in ln]
    assert len(said) == 1 and "awg0.conf" in said[0] and "DUMMY" not in said[0], r.stdout
    assert "rm -rf /var/lib/awg-core" in h.calls(), h.calls()


def test_without_previous_configs_nothing_is_saved_and_nothing_said(tmp_path):
    h = _Host(tmp_path)
    h.put("/var/lib/awg-core/lists/drop.txt", "DUMMY\n")
    (h.root / "root").mkdir()
    r = _post(h)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _saved(h) == []
    assert not [ln for ln in r.stdout.splitlines() if "awg-bot-iface-prev" in ln or "iface-prev" in ln], r.stdout
    assert "rm -rf /var/lib/awg-core" in h.calls(), h.calls()


def test_when_they_cannot_be_moved_out_they_stay_and_the_rest_of_the_state_goes(tmp_path):
    h = _Host(tmp_path)
    _plant(h)                                   # /root нет — каталог для выноса не завести
    r = _post(h)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert "rm -rf /var/lib/awg-core" not in calls and not [c for c in calls if "iface-prev" in c], calls
    assert "rm -rf /var/lib/awg-core/lists" in calls, calls
    assert any(ln.startswith("WARN") and "iface-prev" in ln for ln in r.stdout.splitlines()), r.stdout


def test_an_out_dir_where_no_copy_landed_does_not_stay(tmp_path):
    h = _Host(tmp_path)
    _plant(h)
    (h.root / "root").mkdir()
    prog = "\n".join(["set -uo pipefail", h.stubs(), core_globals("$R"), "cp() { return 1; }",
                      _rooted(_func(CLI, "iface_prev_out")), 'iface_prev_out; echo "rc=$?"'])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.stdout.splitlines()[-1] == "rc=1", r.stdout + r.stderr
    assert _saved(h) == [] and (h.root / PREV.lstrip("/") / "awg0.conf").exists()


def test_a_file_under_its_temporary_name_is_moved_out_too(tmp_path):
    """Перенос принятого файла на своё имя не дошёл (обрыв службы хоста после записи модели): файл администратора
    под временным именем выносится так же — иначе он уходит вместе с состоянием."""
    h = _Host(tmp_path)
    h.put(f"{PREV}/awg0.conf.next", TEXT).chmod(0o644)
    h.put(f"{PREV}/awg0.json.next", "{}")
    (h.root / "root").mkdir()
    r = _post(h)
    assert r.returncode == 0, r.stdout + r.stderr
    saved = _saved(h)
    assert len(saved) == 1 and [p.name for p in saved[0].iterdir()] == ["awg0.conf.next"]
    f = saved[0] / "awg0.conf.next"
    assert f.read_text(encoding="utf-8") == TEXT and f.stat().st_mode & 0o777 == 0o600
