"""Фикстуры установок 4.2.0 (tests/fixtures/db420/): то, на чём будут стоять
тесты перехода на новую схему.

Фикстура, которая не восстанавливается, расходится со своим манифестом или
описывает не ту схему, сделала бы тест миграции бессмысленным: «каждая строка
учтена» сверялась бы с числами, которых в базе нет, а зелёный переход на
выдуманной базе пропустил бы потерю профилей у людей. Секрет, попавший в
публичный репозиторий вместе с фикстурой, не отзывается правкой файла.

Дампы снимает сборщик tests/fixtures/db420/build.py кодом тега v4.2.0; здесь
они только читаются.
"""
from __future__ import annotations

import gzip
import io
import json
import re
import sqlite3
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "db420"
SETS = ("clean", "users", "pair_two_admins", "pair_one_admin", "gateways", "big", "gateway_host")
BACKUP_SETS = ("users", "pair_two_admins")
# похожее на живой токен Telegram: номер бота и 35 знаков секрета
LIVE_TOKEN = re.compile(r"\d{8,10}:[A-Za-z0-9_-]{35}")
TOKEN_KEYS = re.compile(r"^(BOT_TOKEN|GW_BOT_TOKEN(_\d+)?)$")


def _manifest(name: str) -> dict:
    return json.loads((FIX / name / "manifest.json").read_text(encoding="utf-8"))


def _dump_text(name: str) -> str:
    d = FIX / name
    if (d / "base.sql.gz").exists():
        return gzip.decompress((d / "base.sql.gz").read_bytes()).decode("utf-8")
    return (d / "base.sql").read_text(encoding="utf-8")


def _env(name: str) -> dict[str, str]:
    out = {}
    for line in (FIX / name / "env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k] = v
    return out


@pytest.fixture(scope="module")
def restored(tmp_path_factory):
    """Набор → путь к базе, восстановленной из дампа (один раз на модуль: большая
    база восстанавливается секунды)."""
    cache: dict[str, Path] = {}

    def get(name: str) -> Path:
        if name not in cache:
            path = tmp_path_factory.mktemp(f"db420-{name}") / "bot.db"
            con = sqlite3.connect(str(path))
            try:
                con.executescript(_dump_text(name))
            finally:
                con.close()
            cache[name] = path
        return cache[name]
    return get


def _counts(con: sqlite3.Connection) -> dict:
    """Те же счётчики, что пишет сборщик, — по восстановленной базе."""
    one = lambda sql: con.execute(sql).fetchone()[0]          # noqa: E731
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    keys = [r[0] for r in con.execute("SELECT key FROM server_state ORDER BY key")]
    return {
        "profiles": one("SELECT COUNT(*) FROM clients WHERE is_service = 0"),
        "profiles_service": one("SELECT COUNT(*) FROM clients WHERE is_service = 1"),
        "profiles_pending": one("SELECT COUNT(*) FROM clients WHERE activation_status = 'pending'"),
        "devices": one("SELECT COUNT(*) FROM devices"),
        "tg_ids": one("SELECT COUNT(DISTINCT tg_id) FROM clients WHERE tg_id IS NOT NULL"),
        "holders": one("SELECT COUNT(*) FROM clients WHERE kind = 'guest'"),
        "held_devices": one("SELECT COUNT(*) FROM devices WHERE holder_client_id IS NOT NULL"),
        "invites": {"profile": one("SELECT COUNT(*) FROM clients WHERE invite_code IS NOT NULL"),
                    "device": one("SELECT COUNT(*) FROM device_friend WHERE friend_code IS NOT NULL")},
        "gateways": one("SELECT COUNT(*) FROM gateways"),
        "reserve_peer": one("SELECT COUNT(*) FROM reserve_peer"),
        "server_state": {"count": len(keys), "keys": keys},
        "tables": {t: one(f'SELECT COUNT(*) FROM "{t}"') for t in tables},
    }


def _schema(path) -> list[tuple]:
    """sqlite_master без служебных автоиндексов; SQL — без комментариев и с
    одним пробелом между словами: правка комментария в DDL схемой не считается."""
    con = sqlite3.connect(str(path))
    try:
        rows = con.execute("SELECT type, name, tbl_name, sql FROM sqlite_master "
                           "WHERE name NOT LIKE 'sqlite_autoindex_%' ORDER BY type, name").fetchall()
    finally:
        con.close()
    out = []
    for typ, name, tbl, sql in rows:
        text = re.sub(r"--[^\n]*", "", sql or "")
        out.append((typ, name, tbl, " ".join(text.split())))
    return out


# ── состав ───────────────────────────────────────────────────────────────────

def test_every_promised_set_is_on_disk_with_its_files():
    """README обещает семь наборов; у каждого — дамп, conf, env и манифест."""
    on_disk = sorted(p.name for p in FIX.iterdir() if (p / "manifest.json").exists())
    assert on_disk == sorted(SETS), f"наборы на диске {on_disk} не совпадают с обещанными {sorted(SETS)}"
    for name in SETS:
        d = FIX / name
        assert (d / "base.sql").exists() or (d / "base.sql.gz").exists(), f"{name}: нет дампа базы"
        assert (d / "conf" / "app.yaml").exists(), f"{name}: нет conf/app.yaml установки"
        assert (d / "env").exists(), f"{name}: нет env установки"
        assert not list(d.rglob("*.db")), f"{name}: файл *.db в фикстуре — .gitignore его не пропустит"


@pytest.mark.parametrize("name", SETS)
def test_the_manifest_names_code_4_2_0_and_the_role_of_the_install(name):
    m = _manifest(name)
    assert (m["version"], m["tag"]) == ("4.2.0", "v4.2.0"), f"{name}: снят не кодом 4.2.0: {m['version']} {m['tag']}"
    want = "gateway" if name == "gateway_host" else "client"
    assert m["role"] == want, f"{name}: роль в манифесте {m['role']}, а установка — {want}"
    app = (FIX / name / "conf" / "app.yaml").read_text(encoding="utf-8")
    assert bool(re.search(r'^role: "gateway"', app, flags=re.M)) is (want == "gateway"), \
        f"{name}: роль в conf/app.yaml расходится с манифестом"


# ── дамп восстанавливается и описывает ту же схему ───────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_the_dump_restores_into_sqlite_without_errors(name, restored):
    con = sqlite3.connect(str(restored(name)))
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok", f"{name}: база из дампа повреждена"
        assert con.execute("PRAGMA foreign_key_check").fetchall() == [], f"{name}: висячие внешние ключи"
    finally:
        con.close()
    assert _dump_text(name).count("\n") == _manifest(name)["dump_lines"], \
        f"{name}: дамп не тот, по которому писали манифест (число строк разошлось)"


@pytest.mark.parametrize("name", SETS)
def test_the_restored_schema_equals_the_fresh_schema_of_the_current_code(name, restored, db):
    """Пока миграций нет, текущий код открывает базу 4.2.0 как есть — значит, схема
    фикстуры обязана совпадать со схемой свежей базы текущего кода."""
    assert _schema(restored(name)) == _schema(db.path), (
        f"{name}: схема базы 4.2.0 разошлась со свежей схемой текущего кода. Пока миграций нет, это "
        "значит, что схему поменяли без шага миграции. Когда шаги миграции появятся, эту проверку "
        "заменяет другая: миграция приводит фикстуру к полу схемы, а не схема фикстуры равна свежей")


# ── манифест сходится с содержимым ───────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_manifest_counters_match_the_restored_dump(name, restored):
    m = _manifest(name)
    con = sqlite3.connect(str(restored(name)))
    try:
        got = _counts(con)
    finally:
        con.close()
    for key, value in got.items():
        assert m[key] == value, f"{name}: в манифесте {key} = {m[key]!r}, а в базе из дампа {value!r}"
    assert m["user_version"] == 0, \
        f"{name}: у базы 4.2.x счётчик шагов схемы 0 (миграций не было), в манифесте {m['user_version']}"


def test_sets_hold_what_they_were_taken_for(restored):
    """Каждый набор держит состояние, ради которого снят: без него тест миграции
    сверял бы «перенеслось» на пустом месте."""
    def q(name, sql):
        con = sqlite3.connect(str(restored(name)))
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()
    admin = int(_env("clean")["ADMIN_ID"])

    assert q("clean", "SELECT tg_id FROM clients WHERE is_service = 0") == [(admin,)], "в чистой — не один админ"
    assert q("clean", "SELECT COUNT(*) FROM devices")[0][0] == 1, "у чистой нет первого устройства админа"

    dev_bits = {r[0] for r in q("users", "SELECT block_reason FROM devices WHERE block_reason != 0")}
    for bit, why in ((2, "свой лимит трафика"), (4, "общий лимит профиля"), (8, "молча админом"),
                     (16, "с уведомлением"), (32, "самим пользователем"), (64, "пауза"), (1, "истечение")):
        assert any(b & bit for b in dev_bits), f"users: нет устройства с блокировкой «{why}» (бит {bit})"
    assert q("users", "SELECT COUNT(*) FROM client_subscription WHERE status = 'expired'")[0][0] >= 2, \
        "users: нет истёкших подписок (у активного и у ждущего приглашения)"
    assert {r[0] for r in q("users", "SELECT pause_mode FROM client_pause WHERE pause_active_since IS NOT NULL")} \
        == {"user", "admin_fixed"}, "users: нет пауз пользователем и администратором"
    assert q("users", "SELECT COUNT(*) FROM client_grace WHERE grace_used = 1")[0][0] == 1, "users: нет отсрочки"
    assert q("users", "SELECT COUNT(*) FROM clients WHERE tg_id IS NULL AND is_service = 0 AND invite_code IS NOT NULL"
                      " AND activation_status = 'pending'")[0][0] >= 3, "users: мало ждущих приглашений"
    assert q("users", "SELECT COUNT(*) FROM clients WHERE tg_username != ''")[0][0] >= 2, "users: нет @handle"

    peer = {n: q(n, "SELECT peer_admin_id FROM reserve_peer")[0][0] for n in ("pair_two_admins", "pair_one_admin")}
    assert peer["pair_one_admin"] == int(_env("pair_one_admin")["ADMIN_ID"]), "администратор не один на двоих"
    assert peer["pair_two_admins"] not in (0, int(_env("pair_two_admins")["ADMIN_ID"])), "у второго сервера нет своего"
    for n in peer:
        keys = set(_manifest(n)["server_state"]["keys"])
        assert {"rsv_quorum", "rsv_qkeys", "rsv_keys", "rsv_peer_state", "rsv_jrn_out"} <= keys, f"{n}: нет пары/кворума"
        assert q(n, "SELECT capture FROM jrn_meta")[0][0] == 1, f"{n}: журнал данных не включён"
        assert q(n, "SELECT COUNT(*) FROM jrn_events")[0][0] > 0, f"{n}: в журнале нет неподтверждённого хвоста"

    keys = set(_manifest("gateways")["server_state"]["keys"])
    assert {"gwkeep_1", "gwlink_own_lists", "gwlink_snap_1", "gwlink_snap_2", "gw_bot_me_1"} <= keys, \
        f"gateways: не хватает ключей слотов: {sorted(keys)}"
    assert {"GW_BOT_TOKEN", "GW_BOT_TOKEN_2"} <= set(_env("gateways")), "gateways: токены ботов слотов не в env"

    keys = set(_manifest("gateway_host")["server_state"]["keys"])
    assert {"gw_first_panel_sent", "gwcfg_keep", "gwcfg_wait", "gwcfg_pending", "gw_keep_acked"} <= keys, \
        f"gateway_host: не хватает памяток шлюза: {sorted(keys)}"
    assert set(_env("gateway_host")) == {"BOT_TOKEN", "ADMIN_ID"}, "gateway_host: env шлюза — токен и ADMIN_ID"

    size = restored("big").stat().st_size
    assert size > 30 * 1024 * 1024, f"big: база {size} байт — меньше 30 МБ сценария большой базы"


# ── секретов нет ─────────────────────────────────────────────────────────────

def _texts():
    for p in sorted(FIX.rglob("*")):
        if not p.is_file() or p.suffix in (".enc", ".pyc"):
            continue
        if p.suffix == ".gz":
            yield p, gzip.decompress(p.read_bytes()).decode("utf-8")
        else:
            yield p, p.read_text(encoding="utf-8")


def test_nothing_looks_like_a_live_telegram_token():
    """Токен вида живого (номер бота и 35 знаков) без пометки DUMMY — утечка, а
    не заглушка: в публичном репозитории его уже не отозвать правкой файла."""
    found = [f"{p.relative_to(FIX)}: {m.group(0)}" for p, text in _texts()
             for m in LIVE_TOKEN.finditer(text) if "DUMMY" not in m.group(0)]
    assert found == [], "похоже на живые токены Telegram:\n  " + "\n  ".join(found)


@pytest.mark.parametrize("name", SETS)
def test_bot_tokens_in_env_are_dummy_stubs(name):
    tokens = {k: v for k, v in _env(name).items() if TOKEN_KEYS.match(k)}
    assert tokens, f"{name}: в env нет токена бота — установка без него не стартует"
    assert all("DUMMY" in v for v in tokens.values()), f"{name}: токен не заглушка: {sorted(tokens)}"
    assert _env(name)["ADMIN_ID"].isdigit(), f"{name}: ADMIN_ID не число"
    m = _manifest(name)
    assert m["env_keys"] == list(_env(name)), f"{name}: ключи env {list(_env(name))} не те, что в манифесте"


# ── резервные копии ──────────────────────────────────────────────────────────

def _readme_phrase() -> str:
    m = re.search(r"Фраза шифрования копий: `([^`]+)`", (FIX / "README.md").read_text(encoding="utf-8"))
    assert m, "в README нет фразы шифрования копий — копии не открыть"
    return m.group(1)


@pytest.mark.parametrize("name", BACKUP_SETS)
def test_the_backup_opens_with_the_readme_phrase_and_carries_the_same_install(name, monkeypatch, tmp_path):
    """Копия 4.2.0 открывается фразой из README боевыми параметрами argon2id (их в
    файле нет; conftest удешевляет — возвращаем) и несёт базу, conf и env той же
    установки."""
    from nacl import pwhash
    from awgbot.util import secrets_util
    monkeypatch.setattr(secrets_util, "_OPS", pwhash.argon2id.OPSLIMIT_MODERATE)
    monkeypatch.setattr(secrets_util, "_MEM", pwhash.argon2id.MEMLIMIT_MODERATE)
    files = sorted((FIX / name / "backup").glob("awg-bot-backup-main-*.tgz.enc"))
    assert len(files) == 1 and _manifest(name)["backups"] == [files[0].name], \
        f"{name}: копия не одна или не та, что в манифесте: {[f.name for f in files]}"
    raw = secrets_util.decrypt(files[0].read_bytes(), passphrase=_readme_phrase())
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        names = set(tar.getnames())
        assert {"state/backup-meta.json", "state/bot.db", "state/env", "state/conf/app.yaml"} <= names, sorted(names)
        (tmp_path / "bot.db").write_bytes(tar.extractfile("state/bot.db").read())
        env = tar.extractfile("state/env").read().decode("utf-8")
        meta = json.loads(tar.extractfile("state/backup-meta.json").read())
    assert env == (FIX / name / "env").read_text(encoding="utf-8"), f"{name}: env в копии не той установки"
    assert meta.get("role") == "main", f"{name}: метка копии не сервера: {meta}"
    con = sqlite3.connect(str(tmp_path / "bot.db"))
    try:
        got = _counts(con)
    finally:
        con.close()
    m = _manifest(name)
    for key in ("profiles", "devices", "tg_ids", "holders", "held_devices", "invites", "gateways", "reserve_peer"):
        assert got[key] == m[key], f"{name}: в копии {key} = {got[key]!r}, в установке {m[key]!r}"
