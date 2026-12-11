"""Обновление проверяет программы правил хоста в первой половине — ролью из установки и до остановки частей,
сборки ядра и подмены кода. Прогон настоящего awg-bot.sh обвязкой `_Box`; `ensure_fw_tools` подменена
журналом аргументов (её поведение — test_install_fw_tools).

Цена ошибки: роль шлюза принята за сервер — apt ставит пакеты в чужое хозяйство; непрочитанная роль
принята за сервер — то же на шлюзе с испорченным core.env; отказ после остановки частей — обновление
начато и брошено.
"""
from __future__ import annotations

import pytest

from tests5.kit.shell import put_core_env
from tests5.scripts.update.test_review_fixes_update_run import _Box

pytestmark = pytest.mark.unit

TAIL = " — код НЕ подменён, сервис не трогали"
FW = ('ensure_fw_tools() { echo "fw [$1] [$2]" >> "$CALLS"; '
      '[ ! -e "$CALLS.fwfail" ] || die "нет программ правил$2"; }\n')


def _box(tmp_path, role: str | None) -> _Box:
    box = _Box(tmp_path)
    hook = tmp_path / "hook.sh"
    hook.write_text(hook.read_text(encoding="utf-8").replace("ensure_fw_tools() { :; }\n", FW), encoding="utf-8")
    if role is None:
        put_core_env(box.etc, "server").write_text("# роли нет\n", encoding="utf-8")
    else:
        put_core_env(box.etc, role)
    return box


def _calls(box: _Box) -> list[str]:
    return box.calls.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("role, word", [("server", "server"), ("gateway", "gateway"), (None, "")])
def test_the_role_comes_from_the_installation_and_unread_is_not_server(tmp_path, role, word):
    box = _box(tmp_path, role)
    # у шлюза update человека отказывает по роли: обновляет его служебный вход (служба хоста, установщик)
    box.run("__update" if role == "gateway" else "update", str(box.tgz("3.4.1", "new")))
    assert f"fw [{word}] [{TAIL}]" in _calls(box), _calls(box)


def test_a_refusal_stops_nothing_and_moves_no_code(tmp_path):
    box = _box(tmp_path, "server")
    (tmp_path / "calls.log.fwfail").write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.1", "new")))
    assert r.returncode != 0 and r.stderr.rstrip().endswith(TAIL.strip(" —")), r.stderr
    calls = _calls(box)
    assert any(c.startswith("fw [server]") for c in calls), calls
    assert not any(c.startswith(("kernel ", "systemctl stop")) for c in calls), calls
    assert (box.inst / "whose").read_text(encoding="utf-8") == "old"
    assert not any((tmp_path / "t").iterdir()), "распакованное осталось"
