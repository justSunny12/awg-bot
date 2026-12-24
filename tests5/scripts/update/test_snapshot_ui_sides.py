"""awg-bot.sh: спутники хранилища бота в журнале WAL (`ui.db-wal`, `ui.db-shm`) едут в снимке данных вместе с базой и
возвращаются вместе с ней (install/lib/rollback.sh); у отложенной испорченной копии свои имена — снимок их не
берёт, возврат не трогает.

Цена ошибки: база без своего журнала после возврата — потеряны последние коммиты бота, убитого до контрольной точки;
чужой журнал при вернувшейся базе — sqlite подмешал бы его кадры. Скрипт настоящий целиком.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests5.scripts.update.test_snapshot_ui import BROKEN, STORE, _Ui
from tests5.scripts.update.test_update_prev_data import _files

pytestmark = pytest.mark.unit

SHM = {"ui.db-shm": b"DUMMY old shm"}
ASIDE = {f"{BROKEN}-wal": b"DUMMY broken wal", f"{BROKEN}-shm": b"DUMMY broken shm"}


class _Sides(_Ui):
    """Хранилище в журнале WAL: база, её `-wal` и `-shm`; рядом отложенная копия со своими спутниками."""

    def __init__(self, tmp: Path, **kw):
        super().__init__(tmp, **kw)
        for name, raw in {**SHM, **ASIDE}.items():
            (self.ui / name).write_bytes(raw)
        self.store_before = _files(self.ui)


def test_the_snapshot_carries_the_journal_files_of_the_store_and_not_those_of_the_broken_copy(tmp_path):
    host = _Sides(tmp_path)
    host.post_update()
    assert _files(host.snap / "ui") == {**STORE, **SHM}
    assert _files(host.ui) == host.store_before, "снимок тронул хранилище на месте"


def test_rollback_brings_the_journal_files_back_and_leaves_those_of_the_broken_copy(tmp_path):
    host = _Sides(tmp_path).sealed()
    host.bot_lived()
    (host.ui / "ui.db-wal").write_bytes(b"DUMMY new wal")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    got = _files(host.ui)
    assert {k: v for k, v in got.items() if ".broken-" not in k} == {**STORE, **SHM}
    assert {k: got.get(k) for k in ASIDE} == ASIDE
