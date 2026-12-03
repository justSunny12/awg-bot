"""Коды назначения администратора после копии с другой линии — живые и тогда, когда на живой базе
администратора нет.

Цена ошибки: код администратора, выданный чужим сервером, остаётся действующим после восстановления его копии,
а код «первый» новой установки пропадает.
"""
from __future__ import annotations

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C


def test_without_a_live_admin_the_admin_codes_are_the_live_ones(tmp_path):
    def codes(copy, live):
        C.write(copy, "INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
                "VALUES ('copy-admin', 'admin', 'add', ?, 'cli:root', ?)", (S.NOW, S.COPY_AT))
        C.write(live, "INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
                "VALUES ('live-first', 'admin', 'first', ?, 'cli:root', ?)", (S.NOW, S.AFTER))
    got = C.merge(tmp_path, S.by_name("clean_no_live_admin"), before=codes)
    claims = C.rows(got.result, ("claims",), "SELECT code_sha256, purpose, mode FROM claims WHERE purpose = 'admin'")
    assert claims == [("live-first", "admin", "first")], "код копии жив или живой код «первый» пропал"
    assert got.m.ids.pairs("participant", "live") == []
