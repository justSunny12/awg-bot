"""Снимок слияния возврата (`Package.base`, `replica(base=…)`): реплика, с которой стартует гость основы при переезде
без журнала, — на диске основы, пока она нужна возврату.

Цена ошибки: снимка нет — слияние возврата идёт без удалений, и всё, что на втором сервере удалили (профили,
устройства), возвращается на основу; снимок не той реплики — удалённым считается то, чего гость никогда не видел, или
записанное между пакетом и передачей удваивается; снимок, лежащий вечно, — открытая база пользователей на диске без
срока; права шире 0600 — её читает любой процесс хоста; недописанный файл после краха — слияние по обрывку базы.
"""
from __future__ import annotations

import stat
from pathlib import Path

import pytest

from awgbot.agent.reserve.package.model import PkgFailed
from awgbot.agent.wire.pair.words import PkgOk
from tests5.reserve.package import _make as M
from tests5.reserve.package._make import K1


def confirmed(rig: M.Rig, *, force: bool = True) -> int:
    built = rig.package.build(force=force)
    assert built is not None and rig.package.send() is True
    rig.package.word_in(PkgOk(gen=built.gen, fp=built.fp))
    return built.gen


def test_nothing_built_means_no_snapshot(a):
    assert a.package.base(1) is None
    assert a.package.base(0) is None


def test_a_package_without_the_journal_leaves_the_replica_it_carried_privately(a):
    built = a.package.build(force=True)
    assert a.package.send() is True
    path = a.package.base(built.gen)
    assert path is not None, "реплика ушла в пакете, а снимка слияния её поколения нет"
    with open(path, "rb") as f:
        assert f.read() == M.seal().open_blob(a.blob(built.gen), K1), "снимок слияния — не та реплика, что в пакете"
    p = Path(path)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600, "снимок слияния не 0600"
    assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700, "каталог снимков не 0700"
    assert not [n for n in p.parent.iterdir() if n.name.startswith(".")], "после записи остался временный файл"


def test_the_confirmed_and_the_previous_confirmed_snapshots_stay(a):
    one = confirmed(a)
    two = confirmed(a)
    assert a.package.base(one) is not None and a.package.base(two) is not None, \
        "снимок прежнего подтверждённого поколения снят раньше времени"
    three = confirmed(a)
    assert a.package.base(three) is not None and a.package.base(two) is not None
    assert a.package.base(one) is None, "снимок поколения старше прежнего подтверждённого лежит на диске"


def test_an_unconfirmed_snapshot_goes_with_the_next_confirmation(a):
    one = confirmed(a)
    lost = a.package.build(force=True)
    assert lost is not None and a.package.base(lost.gen) is not None
    a.package.send()
    three = confirmed(a)
    assert a.package.base(lost.gen) is None, "снимок неподтверждённого пакета пережил подтверждение следующего"
    assert a.package.base(one) is not None and a.package.base(three) is not None


def test_a_journal_snapshot_leaves_no_merge_snapshot_and_clears_the_old_ones(tmp_path):
    rig = M.make(tmp_path, "mixed")
    plain = confirmed(rig)
    assert rig.package.base(plain) is not None
    rig.journal_on()
    rig.rebuild()
    snap = confirmed(rig)
    assert rig.package.base(snap) is None, "снимок журнала положил снимок слияния"
    assert rig.package.base(plain) is None, "при журнале снимки слияния прежнего пути не сняты"


def test_the_final_replica_of_a_handover_replaces_the_snapshot_of_its_generation(a):
    gen = confirmed(a)
    a.write("INSERT INTO toy_dec(name) VALUES ('after the package')")
    raw, _marks = a.package.replica(base=gen)
    with open(a.package.base(gen), "rb") as f:
        assert f.read() == raw, "снимок слияния — реплика пакета, а не финальная реплика передачи"


def test_a_plain_replica_does_not_touch_the_snapshots(a):
    gen = confirmed(a)
    with open(a.package.base(gen), "rb") as f:
        before = f.read()
    a.write("INSERT INTO toy_dec(name) VALUES ('later')")
    a.package.replica()
    with open(a.package.base(gen), "rb") as f:
        assert f.read() == before, "реплика без `base` заменила снимок слияния"


def test_a_snapshot_that_cannot_be_stored_fails_the_build_and_nothing_is_pending(a):
    blocker = Path(a.kernel.path).parent / "reserve" / "out"
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_bytes(b"not a directory")                 # каталог снимков занят файлом
    with pytest.raises(PkgFailed) as e:
        a.package.build(force=True)
    assert e.value.fault == "store", f"снимок слияния не лёг, а отказ назван {e.value.fault}"
    a.package.send()
    assert a.pkg_words() == [], "пакет без снимка слияния ушёл второй стороне"
