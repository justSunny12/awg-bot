"""Пакет `pkg4` на стенде двух баз (основа и резерв, журнал данных между ними): снимок
основы несёт часть `jrn` и части настроек без номера администратора, гость открывается
по нему, а его администратор — по базе после журнала: привязки, сменившиеся у основы
после снимка, доезжают событиями.

Цена ошибки: номер администратора из снимка, а не из журнала, — гость называет
администратором аккаунт, который основа уже сняла (и первым же стартом возвращает ему
роль решением гостя).
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.common import pairid1
from awgbot.infra import awg
from awgbot.infra.rsvproc import guestadmin
from awgbot.util.rsvpkg import seal
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _tg(subject: int) -> BindingRef:
    return BindingRef(provider="telegram", subject=str(subject), label="", handle="")


def test_the_journal_snapshot_is_a_pkg4_package_with_the_journal_part(duo):
    duo.journal_on()
    built = duo.snapshot()
    blob = bytes.fromhex(built["blob"])
    assert seal.record_of(blob) == pairid1.PKG_RECORD
    parts = seal.open_parts(blob, duo.a.reserve_k())
    assert set(parts) == set(pairid1.PKG_PARTS) - {seal.DB_PART}, sorted(parts)
    assert "ADMIN_ID" not in json.dumps(parts)
    assert duo.b.reserve_pkg_in_present(), "резерв не считает снимок нового формата данными для переезда"


def test_the_guest_administrator_follows_the_bindings_changed_after_the_snapshot(duo):
    ident = duo.a.agent.identity
    ident.admin_put([_tg(7101), _tg(7102)])
    duo.journal_on()                                       # снимок — при двух аккаунтах, основной 7101
    ident.admin_put([_tg(7102)])                           # после снимка: основной аккаунт снят — событием
    for _ in range(3):
        duo.tick()
    from awgbot.domain.services.reserve.package import guest_pkg_path
    with open(guest_pkg_path(), "rb") as f:
        snap = seal.open_blob(f.read(), duo.a.reserve_k()).read()
    (duo.tmp / "snapshot.db").write_bytes(snap)
    assert guestadmin.admin_tg(duo.tmp / "snapshot.db") == 7101, "условие теста: в снимке основной — прежний"
    duo.open_guest(button=False)
    assert guestadmin.admin_tg(duo.gdb.path) == 7102
