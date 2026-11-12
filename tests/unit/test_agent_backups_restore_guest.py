"""Восстановление операциями договора копий: скачанный выпуск копии уходит из каталога
копий вместе со своей подписью на каждом пути, где он больше не нужен (отказ подготовки,
отказ запуска, «отказаться»); гостевой экземпляр получает отказ `guest` у осмотра,
подготовки и запуска раньше, чем что-то читается, скачивается или ложится на диск.

Цена ошибки: подпись без архива висит в каталоге копий и выглядит подписью следующего
архива; гостевой экземпляр, начавший восстановление, качает выпуск и кладёт файл
восстановления на чужом хосте, а отказ приходит не тем кодом.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from awgbot.agent.backups import _ports, _restore
from awgbot.agent.backups import model as bm
from awgbot.domain.fleet import restore as fleet_restore
from awgbot.proto.errors import ApiError
from tests.backupsstand import Stand

pytestmark = pytest.mark.unit

FP = "aaaaaaaaaaaa"
UP = {"release": {"kind": "up", "version": "4.9.1", "digest": "sha256:DUMMY"}}


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path)
    yield s
    s.close()


def _why(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


def _with_release(st: Stand) -> tuple[Path, Path]:
    """Переход на выпуск копии: «скачивание» кладёт архив и подпись рядом, как порт выпуска."""
    folder = st.root / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / "restore-pending.release.tgz"
    sig = Path(str(archive) + _ports.SIG_SUFFIX)

    def fetch(rel):
        st.w.calls.append(("fetch",))
        archive.write_bytes(b"DUMMY-release")
        sig.write_bytes(b"DUMMY-sig")
        return str(archive)

    st.w.release_plan = {"kind": "up", "version": "4.9.1", "error": "", "release": object()}
    st.ports.release.fetch = fetch                                   # type: ignore[method-assign]
    st.bk.stash(FP, b"DUMMY-copy", UP, "")
    return archive, sig


def _fd(st: Stand, raw: bytes) -> int:
    p = st.root / "incoming.bin"
    p.write_bytes(raw)
    return os.open(p, os.O_RDONLY)


def test_the_suffix_is_the_one_the_release_is_signed_under():
    assert _ports.SIG_SUFFIX == fleet_restore.SIG_SUFFIX


# ── выпуск копии уходит с подписью ───────────────────────────────────────────

def test_a_failed_preparation_removes_the_release_and_its_signature(st):
    archive, sig = _with_release(st)
    real = st.files.write_new

    def write_new(path, data):
        if Path(path).name == _restore.RESTORE_PENDING:
            raise OSError("DUMMY disk full")
        real(path, data)

    st.files.write_new = write_new                                    # type: ignore[method-assign]
    with pytest.raises(OSError):
        st.bk.restore_prepare(FP)
    assert ("fetch",) in st.w.calls
    assert not archive.exists() and not sig.exists()
    assert st.bk.live.ready is None and st.w.running is False


def test_a_failed_launch_removes_the_release_and_its_signature(st):
    archive, sig = _with_release(st)
    st.bk.restore_prepare(FP)
    assert archive.exists() and sig.exists() and st.bk.live.ready.release == str(archive)
    st.w.spawn_fails = OSError("DUMMY no unit")
    assert _why(lambda: st.bk.restore_start(FP))["why"] == bm.LAUNCH
    assert not archive.exists() and not sig.exists()


def test_dropping_the_copy_removes_the_release_and_its_signature(st):
    archive, sig = _with_release(st)
    st.bk.restore_prepare(FP)
    st.bk.restore_drop(FP)
    assert not archive.exists() and not sig.exists()
    assert not (st.root / "backups" / _restore.RESTORE_PENDING).exists()


def test_a_release_without_a_signature_is_removed_all_the_same(st):
    archive, sig = _with_release(st)
    st.bk.restore_prepare(FP)
    sig.unlink()
    st.bk.restore_drop(FP)
    assert not archive.exists() and st.bk.live.ready is None


def test_a_launched_restore_keeps_the_release_and_its_signature(st):
    """Запущенному восстановлению выпуск нужен: уборка — только на отказе и «отказаться»."""
    archive, sig = _with_release(st)
    st.bk.restore_prepare(FP)
    st.bk.restore_start(FP)
    assert archive.exists() and sig.exists()
    [started] = [c for c in st.w.calls if c[0] == "restore"]
    assert started[2] == str(archive)


# ── гостевой экземпляр ───────────────────────────────────────────────────────

def _host_calls(st: Stand) -> list[tuple]:
    return [c for c in st.w.calls if c[0] in ("running", "release_plan", "fetch", "restore", "verdict")]


def test_the_guest_refuses_to_prepare_before_anything(st):
    _with_release(st)
    st.w.guest = True
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.GUEST}
    assert _host_calls(st) == []
    assert sorted(p.name for p in (st.root / "backups").iterdir()) == [_restore.RESTORE_STASH_DIR]
    assert st.bk.live.ready is None and st.bk.stashed(FP) is not None


def test_the_guest_refuses_to_start_before_anything(st):
    archive, sig = _with_release(st)
    st.bk.restore_prepare(FP)
    ready = st.bk.live.ready
    st.w.calls.clear()
    st.w.guest = True
    assert _why(lambda: st.bk.restore_start(FP)) == {"why": bm.GUEST}
    assert _host_calls(st) == [] and st.w.running is False
    assert st.bk.live.ready == ready and archive.exists() and sig.exists()
    assert st.bk.stashed(FP) is not None


def test_the_guest_refuses_to_inspect_and_the_descriptor_is_closed(st):
    st.w.guest = True
    fd = _fd(st, b"DUMMY-not-read")
    assert _why(lambda: st.bk.inspect(fd, "DUMMY.tgz.enc")) == {"why": bm.GUEST}
    with pytest.raises(OSError):
        os.fstat(fd)
    assert _host_calls(st) == []
    assert not (st.root / "backups").exists(), "осмотр гостя положил файл вопроса"
