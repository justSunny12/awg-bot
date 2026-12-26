"""awg-bot.sh: перезагрузка посреди второй половины, когда незафиксированный снимок той же прежней
версии лежал ещё до этого прогона.

Так бывает после возврата с данными, кончившегося «данные из снимка легли не полностью — снимок оставлен»:
код прежний, а снимок первой попытки остался. Повтор того же обновления, оборванный перезагрузкой до того,
как вторая половина сняла свой снимок, не должен класть на нынешние данные снимок первой попытки —
всё, что изменилось между попытками, пропало бы молча. Отметка второй половины помнит время снимка,
лежавшего до прогона (SNAP=). Обвязка — tests5/scripts/update/test_update_post_reboot.py.
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

import pytest

from tests5.scripts.update.test_update_post_reboot import _boot, _reboot_at
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

BETWEEN = b"DUMMY database changed between the attempts"


def _stale_host(tmp_path: Path) -> tuple[_Cross, int]:
    """Хост после первой половины повтора, а рядом — незафиксированный снимок первой попытки (на трое
    суток старше), снятый с тех же путей. Данные между попытками изменились."""
    root = tmp_path / "h"
    first = _Cross(root)
    _reboot_at(first, "ensure_host_autostart")
    assert (first.snap / "meta").exists()
    kept = tmp_path / "first-snap"
    shutil.copytree(first.snap, kept, symlinks=True)
    shutil.rmtree(root)
    host = _Cross(root)                                    # те же пути: каталог AWG из meta снимка — на месте
    shutil.copytree(kept, host.snap, symlinks=True)
    stale_at = int(time.time()) - 3 * 86400
    meta = host.snap / "meta"
    text, n = re.subn(r"^AT=\d+$", f"AT={stale_at}", meta.read_text(encoding="utf-8"), count=1, flags=re.M)
    assert n == 1
    meta.write_text(text, encoding="utf-8")
    assert not (host.snap / "code").exists(), "снимок первой попытки должен быть незафиксированным"
    (host.data / "bot.db").write_bytes(BETWEEN)
    return host, stale_at


def test_a_snapshot_left_before_this_run_is_not_laid_over_the_current_data(tmp_path):
    """Перезагрузка до снимка этого прогона: код — прежний, данные — нынешние. Взяв снимок первой попытки,
    старт службы хоста вернул бы базу трёхдневной давности поверх всего, что случилось после."""
    host, stale_at = _stale_host(tmp_path)
    _reboot_at(host, "build_venv")                         # до prev_data_begin: свой снимок не снят
    assert f"AT={stale_at}" in (host.snap / "meta").read_text(encoding="utf-8").splitlines(), "снимок первой попытки тронут"
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old", "прежняя версия не вернулась"
    assert (host.data / "bot.db").read_bytes() == BETWEEN, \
        "на нынешние данные лёг снимок, лежавший до этого прогона"
    assert not (host.rootdir / "update-post").exists()


def test_the_snapshot_of_this_run_still_comes_back_after_a_stale_one(tmp_path):
    """Вторая половина сняла прежний снимок и свой (время — другое): после перезагрузки данные этого
    снимка возвращаются, как и без лежавшего до прогона."""
    host, stale_at = _stale_host(tmp_path)
    _reboot_at(host, "ensure_host_autostart")             # свой снимок уже снят
    at = [ln for ln in (host.snap / "meta").read_text(encoding="utf-8").splitlines() if ln.startswith("AT=")]
    assert at and at[0] != f"AT={stale_at}", "снимок этого прогона не снят"
    (host.data / "bot.db").write_bytes(b"DUMMY written by the new version")
    r = _boot(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old"
    assert (host.data / "bot.db").read_bytes() == BETWEEN, "данные снимка этого прогона не вернулись"
    assert not host.snap.exists() and not (host.rootdir / "update-post").exists()
