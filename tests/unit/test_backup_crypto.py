"""Секрет шифрования бэкапов сервера AWG: только фраза, в БД; бэкапы — только у сервера."""
from __future__ import annotations

import base64

import pytest
from nacl import utils as nacl_utils

import awgbot.common.config as cfg
from awgbot.common import compat
from awgbot.domain.backup.crypto import MIN_PASSPHRASE_LEN


def test_passphrase_lives_in_db(services):
    assert not services.backup_encryption_enabled() and services.backup_encryption_mode() == ""
    with pytest.raises(ValueError):
        services.backup_set_passphrase("short")
    services.backup_set_passphrase("a" * MIN_PASSPHRASE_LEN)
    assert services.backup_encryption_mode() == "passphrase"
    assert services.backup_enc_kwargs() == {"passphrase": "a" * MIN_PASSPHRASE_LEN}


def test_the_random_key_of_the_old_scheme_is_no_encryption(services, monkeypatch):
    """Фраза обязательна: случайный ключ, перенесённый в БД до v2.10.0,
    шифрованием не считается ни у какой роли — раздел и копии как без фразы."""
    key = nacl_utils.random(32)
    services.db.set_state("backup_key", base64.b64encode(key).decode())
    for role in ("client", "gateway"):
        monkeypatch.setattr(cfg, "ROLE", role)
        assert services.backup_encryption_mode() == "" and services.backup_enc_kwargs() is None
        assert not services.backup_encryption_enabled()
    services.backup_set_passphrase("correct horse battery")
    assert services.backup_encryption_mode() == "passphrase"


def test_make_backup_without_secret_makes_no_file(services, monkeypatch, tmp_path):
    """Открытых копий нет: без секрета — отказ, файла нет; с ним — .tgz.enc."""
    from awgbot.domain.backup.crypto import BackupKeyMissing
    monkeypatch.setattr(cfg, "BACKUP_DIR", tmp_path)
    monkeypatch.setattr(cfg, "DB_PATH", tmp_path / "bot.db")
    (tmp_path / "bot.db").write_bytes(b"db")
    from awgbot.infra import awg
    monkeypatch.setattr(awg, "read_local", lambda p: (_ for _ in ()).throw(awg.AwgError("no conf")))
    with pytest.raises(BackupKeyMissing):
        services.make_backup()
    assert not list(tmp_path.glob("awg-bot-backup-*")), "без фразы файл копии появился"
    services.backup_set_passphrase("correct horse battery")
    paths = services.make_backup()
    assert paths and paths[0].endswith(".tgz.enc")


PHRASE = "correct horse battery"


def _archive(meta: dict | None = None, *, env: str = "", db: bytes | None = None) -> bytes:
    import io, json, tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def add(name, raw):
            ti = tarfile.TarInfo(name); ti.size = len(raw); tar.addfile(ti, io.BytesIO(raw))
        if meta is not None:
            add("state/backup-meta.json", json.dumps(meta).encode())
        if env:
            add("state/env", env.encode())
        if db is not None:
            add("state/bot.db", db)
    return buf.getvalue()


def _meta(**kw) -> dict:
    from awgbot.infra import awglock
    m = {"schema": 2, "role": "main", "created_at": "2026-10-09T10:00:00+03:00", "version": "4.0.0",
         "awg_gen": awglock.generation(), "db_line": "", "gateways": []}
    m.update(kw)
    return m


@pytest.fixture()
def v400(monkeypatch):
    # версии сценариев названы от линии 4.0.0: что осмотр делает с копией ниже линии, в линии
    # и новее кода, от значения самой линии не зависит
    from awgbot.common import compat
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "4.0.0")
    monkeypatch.setattr(cfg, "INSTALLED_VERSION", "4.0.0")
    monkeypatch.setattr(cfg, "ROLE", "client")


def test_backup_meta_is_schema_three_inside_the_archive(services, monkeypatch, tmp_path, v400):
    import io, json, tarfile
    monkeypatch.setattr(cfg, "DB_PATH", tmp_path / "nope.db")
    monkeypatch.setattr(cfg, "ENV_PATH", None)
    monkeypatch.setattr(cfg, "CONF_DIR", tmp_path / "noconf")
    raw = services.build_backup_archive()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        meta = json.loads(tar.extractfile("state/backup-meta.json").read())
    assert meta["schema"] == 3 and meta["role"] == "main" and meta["version"] == "4.0.0" and meta["created_at"]
    assert meta["db_line"] == services.db.get_state("db_line") and len(meta["db_line"]) == 16
    assert "awg_gen" in meta and "digest" in meta and meta["gateways"] == []


def test_inspect_refuses_with_words(services, monkeypatch, tmp_path, v400):
    """Отказы осмотра: открытый файл, схема 1, версия ниже 4.0.0, другая версия без digest,
    другое поколение, другой админ, копия шлюза прежних версий, фраза."""
    from awgbot.util import secrets_util
    db = services.db_snapshot_bytes(services.db.path)

    def enc(meta, env=f"ADMIN_ID={cfg.ADMIN_ID}\n", phrase=PHRASE):
        return secrets_util.encrypt(_archive(meta, env=env, db=db), passphrase=phrase)

    def err(blob):
        r = services.inspect_backup(blob, "b.tgz.enc")
        assert not r["ok"], r
        return r["error"]

    assert "не зашифрован" in err(_archive(_meta(), db=db))
    assert "не задана" in err(enc(_meta()))
    services.backup_set_passphrase(PHRASE)
    assert "ключевая фраза не подходит" in err(enc(_meta(), phrase="wrong-phrase!"))
    # метки схемы нет — копия старше нижней границы копий: отказ называет её, а не линию совместимости
    assert err(enc({"role": "main", "created_at": "2026-09-09T10:00:00+03:00", "version": "3.4.0"})) == \
        f"резервная копия снята версией 3.4.0 — резервные копии версий до {compat.BACKUP_FLOOR} не применяются"
    assert err(enc(_meta(version="3.4.0"))) == \
        f"резервная копия снята версией 3.4.0 — резервные копии версий до {compat.BACKUP_FLOOR} не применяются"
    # новее кода — не отказ, а переход вверх; без digest — сборка не из выпуска (отказ)
    assert err(enc(_meta(version="4.1.0"))) == \
        "резервная копия снята на сборке не из выпуска (v4.1.0) — восстановить её можно только на той же версии"
    from awgbot.infra import awglock
    monkeypatch.setattr(awglock, "generation", lambda: 2)
    assert "другом поколении AmneziaWG" in err(enc(_meta(awg_gen=1)))
    monkeypatch.setattr(awglock, "generation", lambda: 1)
    assert err(enc(_meta(awg_gen=1), env="ADMIN_ID=4242\n")) == \
        "резервная копия другого администратора — из чата её не восстановить; на сервере: sudo awg-bot restore <файл>"
    assert "резервная копия шлюза прежних версий" in err(enc({"role": "gw", "created_at": "2026-09-09T10:00:00+03:00"}))
    assert not services.inspect_backup(b"garbage", "b.tgz")["ok"]
    ok = services.inspect_backup(enc(_meta(awg_gen=1, version="4.0.0.2")), "x.bin")
    assert ok["ok"] and ok["created_at"].startswith("2026-10-09") and ok["plan"]["line"] in ("same", "clean")


def test_the_floor_reads_versions_with_and_without_a_patch(v400):
    from awgbot.common import compat
    assert compat.below_floor("3.4.0") and not compat.below_floor("4.0.0") and compat.below_floor("")


def test_the_gateway_has_no_backups(services):
    """Своих копий у шлюза нет: копия шлюза прежних версий у сервера — отказ."""
    from awgbot.util import secrets_util
    services.backup_set_passphrase(PHRASE)
    r = services.inspect_backup(secrets_util.encrypt(_archive(_meta(role="gw")), passphrase=PHRASE), "b.tgz.enc")
    assert not r["ok"] and "резервная копия шлюза прежних версий" in r["error"], r


def test_db_snapshot_carries_transactions_still_in_the_wal(tmp_path):
    """Бот пишет в WAL; побайтовое чтение bot.db отдавало базу без последних
    транзакций — устройство без ключа после восстановления. backup API снимает
    согласованную копию и при открытом писателе."""
    import sqlite3
    from awgbot.domain.backup.archive import BackupArchiveMixin
    path = tmp_path / "bot.db"
    w = sqlite3.connect(path)
    w.execute("PRAGMA journal_mode=WAL")
    w.execute("CREATE TABLE t (v TEXT)")
    w.commit()
    w.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    w.execute("INSERT INTO t VALUES ('in-wal')")
    w.commit()                                   # лежит в bot.db-wal, писатель открыт
    raw = BackupArchiveMixin.db_snapshot_bytes(path)
    assert raw and raw[:16] == b"SQLite format 3\x00"
    assert b"in-wal" not in path.read_bytes(), "тест не воспроизводит WAL — строка уже в файле"
    snap = tmp_path / "snap.db"
    snap.write_bytes(raw)
    assert sqlite3.connect(snap).execute("SELECT v FROM t").fetchall() == [("in-wal",)]
    w.close()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".snap-")], "временный файл снимка остался"
    assert BackupArchiveMixin.db_snapshot_bytes(tmp_path / "nope.db") is None


def test_backup_extra_is_the_servers(services, make_active_client, monkeypatch, tmp_path):
    """Один список «что сверх БД» на копию из чата, по почте и awg-bot backup:
    конфиг интерфейса и линки слотов; шлюзовой ветки состава больше нет."""
    awgdir = tmp_path / "awg"; awgdir.mkdir()
    # конфиг интерфейса сервера отдаёт служба хоста (выгрузкой копии): он — у неё
    (awgdir / f"{cfg.AWG_INTERFACE}.conf").write_text("[Interface]\nPrivateKey = DUMMY\n", encoding="utf-8")
    (awgdir / "awglink.conf").write_text("link", encoding="utf-8")
    monkeypatch.setattr(cfg, "AWG_DIR", str(awgdir))
    dev = services.add_device(make_active_client(device_limit=3).id, "pi")
    services.db.gateway_add(dev.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    names = [n for n, _ in services.backup_extra()]
    assert f"awg/{cfg.AWG_INTERFACE}.conf" in names and "awg/awglink.conf" in names, names
    assert not any(n.startswith("awg-gw/") for n in names)
    monkeypatch.setattr(cfg, "ROLE", "gateway")
    assert [n for n, _ in services.backup_extra()] == names and services.agent.backups.role() == "main"


def test_drop_after_restore_goes_through_the_bots_single_entry(core_inproc, tmp_path):
    """--apply-blocks — тот же awg.block_ip, что у бота, а он — единый вход
    блокировок через core: адреса из итога слияния встают в набор ядра и в
    принятый список core. Пойди восстановление мимо этого входа — core при
    следующей сверке снял бы «чужие» блокировки, и заблокированное в бэкапе
    устройство после восстановления ходило бы свободно."""
    import json
    from awgbot.infra import coreclient
    from tools import restore_merge
    report = tmp_path / "restore-merge.json"
    report.write_text(json.dumps({"blocked": ["10.8.1.5", "10.8.1.7"]}), encoding="utf-8")
    assert restore_merge.main(["--apply-blocks", str(report)]) == 0
    assert sorted(core_inproc.kernel.set or []) == ["10.8.1.5", "10.8.1.7"], \
        f"адреса итога не встали в ядро: {core_inproc.kernel.set}"
    held = coreclient.fw().drop_get()
    assert sorted(held.addrs) == ["10.8.1.5", "10.8.1.7"] and held.gen >= 1, \
        f"принятый список core не знает блокировок восстановления: {held}"
    assert core_inproc.kernel.forward == [], "блокировки легли правилами iptables, а не в core"
