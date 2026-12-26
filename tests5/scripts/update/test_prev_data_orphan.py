"""Уборка снимка данных (`__prev_data_sweep`), который не зафиксирован и решать который некому.

Так он остаётся, когда сторож отказал в откате и снят, или возврат с данными кончился «снимок оставлен»:
ни сторожа, ни удержания набора, ни отметки второй половины, ни журнала возврата. В снимке — копия базы,
токена бота и закрытых ключей; без срока она лежала бы рядом с кодом бессрочно. Срок считается от
времени снимка (AT). Пока есть кто-то из тех, кто его решит, снимок — «ждёт фиксации».
"""
from __future__ import annotations

import re
import time

import pytest

from tests5.scripts.update.test_update_prev_data import OLD, _Cross

pytestmark = pytest.mark.unit


def _orphan(tmp_path) -> _Cross:
    """Вторая половина сняла снимок и взвела сторожа; сторож потом снят, ничего не решив."""
    host = _Cross(tmp_path)
    host.post_update()
    assert (host.snap / "meta").exists() and not (host.snap / "code").exists()
    for f in (host.rootdir / "update-guard", host.data / "update-guard"):
        f.unlink(missing_ok=True)
    for name in ("update-hold", "update-post", "prev-return"):
        assert not (host.rootdir / name).exists(), name
    return host


def _taken(host: _Cross, days: float) -> None:
    """Снимок снят `days` суток назад."""
    meta = host.snap / "meta"
    text, n = re.subn(r"^AT=\d+$", f"AT={int(time.time() - days * 86400)}", meta.read_text(encoding="utf-8"),
                      count=1, flags=re.M)
    assert n == 1
    meta.write_text(text, encoding="utf-8")


def test_an_orphan_snapshot_waits_within_the_term(tmp_path):
    host = _orphan(tmp_path)
    _taken(host, 6.9)
    r = host.run("__prev_data_sweep")
    assert (r.returncode, r.stdout) == (0, f"pending {OLD}\n"), r.stdout + r.stderr
    assert (host.snap / "meta").exists(), "снимок ушёл раньше срока"


def test_an_orphan_snapshot_goes_after_the_term(tmp_path):
    """Решать некому и срок вышел — снимок уходит, как зафиксированный: прежде он лежал бы бессрочно,
    хотя справочник обещает семь дней."""
    host = _orphan(tmp_path)
    _taken(host, 7.1)
    r = host.run("__prev_data_sweep")
    assert (r.returncode, r.stdout) == (0, f"dropped {OLD}\n"), r.stdout + r.stderr
    assert not host.snap.exists(), "снимок, решать который некому, остался после срока"
    assert host.whose() == "new", "уборка снимка тронула код"


@pytest.mark.parametrize("marker", ["update-guard", "update-hold", "update-post", "prev-return"],
                         ids=["guard", "hold", "second-half", "return-journal"])
def test_a_snapshot_someone_will_decide_waits_past_the_term(tmp_path, marker):
    """Сторож, удержание набора, отметка второй половины или журнал возврата — снимок им ещё нужен:
    уборка по сроку отняла бы у них данные, и прежний код встал бы над данными новой версии."""
    host = _orphan(tmp_path)
    _taken(host, 30)
    (host.rootdir / marker).write_text("DUMMY\n", encoding="utf-8")
    r = host.run("__prev_data_sweep")
    assert (r.returncode, r.stdout) == (0, f"pending {OLD}\n"), (marker, r.stdout + r.stderr)
    assert (host.snap / "meta").exists(), f"снимок ушёл при {marker}"


def test_an_orphan_snapshot_with_an_unreadable_time_waits(tmp_path):
    """Время снимка не по форме — не срок: по испорченной отметке путь назад не убирается."""
    host = _orphan(tmp_path)
    meta = host.snap / "meta"
    meta.write_text(re.sub(r"^AT=\d+$", "AT=x", meta.read_text(encoding="utf-8"), flags=re.M), encoding="utf-8")
    r = host.run("__prev_data_sweep")
    assert (r.returncode, r.stdout) == (0, f"pending {OLD}\n"), r.stdout + r.stderr
    assert (host.snap / "meta").exists()
