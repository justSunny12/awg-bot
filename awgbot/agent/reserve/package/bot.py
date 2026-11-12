"""
bot.py — часть бота пакета: реплика БД (едет двоичной частью `db` пакета, не
внутри JSON), значения настроек по белому списку, env.

Реплика — согласованный снимок базы (backup API) без таблиц истории и без
того, что резерву не нужно никогда: закрытых ключей устройств, фразы и ключа
бэкапов, ключей слотов и заявок сопряжения, состояния обновлений и самого
резерва, токенов ботов шлюзов. Идентичность едет не вся: участники, их роли,
привязки Telegram и коды приглашений и передачи устройств — да; привязки
`cli:root` и ключей API, сами ключи API и код администратора — нет (на втором
сервере `cli:root` — его root, ключи основы там не действуют, код администратора
живёт минуты и только на своём сервере). Какие строки общие — условие строки
таблицы в реестре (`util/dbnames.ROWS`), одно с журналом и слиянием. Из
`server_state` едут только ключи белого
списка `GUEST_STATE` (пометка `replica` ключа в реестре владения,
`proto/owners.toml`); новый ключ без неё в пакет не попадает — сторож в
тестах это проверяет по реальной базе.

Настройки — значения из `conf/*.yaml` по белому списку файлов; строки,
похожие на пути, отбрасываются: файловые ключи резерв ставит сам. Из
`reserve.yaml` едут только цифры кворума основы и порт её ответчика
(`app_guest.reserve`, через Timing — числа известных ключей): гость ведёт её
линию теми же цифрами, что ушли её шлюзам.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from typing import Any

from awgbot.agent.kernel import state as _state
from awgbot.proto import owners

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
moved: Any = None                                   # awgbot.util.rsvjrn.moved
HISTORY_TABLES: Any = None                          # awgbot.util.dbnames.HISTORY_TABLES
HOST_TRIMMED: Any = None                            # awgbot.util.dbnames.HOST_TRIMMED
ROWS: Any = None                                    # awgbot.util.dbnames.ROWS
rows_sql: Any = None                                # awgbot.util.dbnames.rows_sql

# ключи состояния, которые едут в реплику (остальные — нет): поле replica ключа в реестре
# владения — ящик и код выхода из паузы, решение о резолвере, активный слот и ручной выбор,
# отметка «переподключи VPN», окно переезда профилей
GUEST_STATE: tuple[str, ...] = owners.load().state_forms(replica="in")
# что не едет никогда — сторож: ключ с таким началом в реплике — ошибка сборки. Начала
# записаны в реестре отдельно от ключей: второй взгляд на случай ключа, записанного едущим по ошибке
FORBIDDEN_STATE: tuple[str, ...] = owners.load().state_prefixes(replica="never")
# файлы настроек, значения которых едут (`conf/<имя>.yaml`)
CONF_FILES: tuple[str, ...] = ("subscription", "grace", "limits", "pause", "quiet_hours", "notifications",
                               "email", "resource_alerts")
# разделы app.yaml, которые едут (без путей)
APP_SECTIONS: tuple[str, ...] = ("client_config", "routing", "bonus", "timezone")
FORBIDDEN_CONF: tuple[str, ...] = ("awg", "network", "docker", "backup", "gateway", "updates", "reserve",
                                   "bot_identity", "dnsmasq_conf", "dnsmasq_service", "conf_dir")
ENV_KEYS: tuple[str, ...] = ("BOT_TOKEN", "ADMIN_ID")
# Ключи app.yaml из запрещённых разделов, которые гостю всё же нужны: без них
# гость не соберёт ссылки и конфигурации пользователей (адрес,
# порт и подсеть — те же, что у основы: клон несёт её интерфейс) и не отличит
# своего протокола. Ровно этот перечень, ничего с путями.
APP_GUEST_KEYS: dict[str, tuple[str, ...]] = {
    "awg": ("protocol_id",),
    "network": ("server_host", "server_port", "subnet_prefix", "subnet_cidr", "ip_host_start", "ip_host_end"),
}


class BotPartError(ValueError):
    """Часть бота не собралась или не прошла сторожа."""


def _looks_like_path(v) -> bool:
    return isinstance(v, str) and v.startswith("/")


def _clean(obj):
    """Снять пути и запрещённые ключи рекурсивно."""
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()
                if k not in FORBIDDEN_CONF and not _looks_like_path(v)}
    if isinstance(obj, list):
        return [_clean(v) for v in obj if not _looks_like_path(v)]
    return obj


def conf_part(conf_dir: str) -> dict:
    """Значения настроек по белому списку: {имя файла: {…}}, app — только разделы."""
    import yaml
    out: dict = {}
    for name in CONF_FILES:
        path = os.path.join(conf_dir, f"{name}.yaml")
        try:
            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(data, dict):
            out[name] = _clean(data)
    try:
        with open(os.path.join(conf_dir, "app.yaml"), encoding="utf-8") as f:
            app = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        app = {}
    if isinstance(app, dict):
        out["app"] = {k: _clean(app[k]) for k in APP_SECTIONS if k in app}
    return out


def guest_part(conf_dir: str) -> dict:
    """Ключи запрещённых разделов app.yaml, нужные гостю (APP_GUEST_KEYS):
    только скаляры, не пути. Отдельная часть бота (`app_guest`), не внутри
    значений настроек: сторож «разделов хоста в настройках нет» остаётся строгим."""
    import yaml
    try:
        with open(os.path.join(conf_dir, "app.yaml"), encoding="utf-8") as f:
            app = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        return {}
    out: dict = {}
    for sec, keys in APP_GUEST_KEYS.items():
        src = app.get(sec) if isinstance(app, dict) else None
        if not isinstance(src, dict):
            continue
        vals = {k: src[k] for k in keys if k in src and isinstance(src[k], (str, int, float, bool))
                and not _looks_like_path(src[k])}
        if vals:
            out[sec] = vals
    out["reserve"] = guest_reserve(conf_dir)
    return out


def guest_reserve(conf_dir: str) -> dict:
    """Цифры кворума основы и порт её ответчика (`reserve.quorum`, `reserve.rf_block_minutes`) —
    гостю: на резерве он ведёт её линию теми же цифрами, что ушли её шлюзам документом, а
    раздел reserve в настройки пакета не едет. Через Timing: только известные ключи, числа."""
    import yaml
    try:
        with open(os.path.join(conf_dir, "reserve.yaml"), encoding="utf-8") as f:
            rsv = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        rsv = {}
    return guest_reserve_norm(rsv if isinstance(rsv, dict) else {})


def guest_reserve_norm(rsv: dict) -> dict:
    """{quorum: {…, port}, rf_block_minutes} из раздела вида reserve.yaml — тот же разбор, что у
    сервера (Timing.from_settings), в ту же раскладку: сборка пакета и запись reserve.yaml гостя."""
    from awgbot.common.quorum.timing import Timing
    q = rsv.get("quorum")
    t = Timing.from_settings(q if isinstance(q, dict) else {}, rsv.get("rf_block_minutes"))
    digits = t.to_settings()
    rf = digits.pop("rf_block_minutes")
    return {"quorum": {**digits, "port": t.port}, "rf_block_minutes": rf}


LISTS_MAX = 200_000                  # строк в кэше одного вида — потолок части


def lists_part(data_dir: str) -> dict:
    """Кэш списков РФ-доступа (`routing-<вид>.lst` в каталоге данных): {вид:
    [строки]} — гостю, у которого источники списков недоступны (HOST_ONLY)."""
    out: dict = {}
    try:
        names = sorted(os.listdir(data_dir))
    except OSError:
        return out
    for name in names:
        if not name.startswith("routing-") or not name.endswith(".lst"):
            continue
        kind = name[len("routing-"):-len(".lst")]
        if not kind.replace("_", "").isalnum():
            continue
        try:
            with open(os.path.join(data_dir, name), encoding="utf-8") as f:
                lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
        except OSError:
            continue
        out[kind] = lines[:LISTS_MAX]
    return out


def env_part(token: str, admin_id: int) -> dict:
    return {"BOT_TOKEN": str(token or ""), "ADMIN_ID": int(admin_id or 0)}


def replica(db_path: str) -> bytes:
    """Снимок базы без истории и лишних секретов — байты файла SQLite."""
    return replica_marked(db_path)[0]


def _jrn_marks(con) -> dict:
    """Отметки журнала из копии базы (до чистки): линия, эпоха, последний номер
    события и последней дельты счётчиков — снимок держит всё по них включительно."""
    def one(sql: str, args=()) -> object:
        try:
            row = con.execute(sql, args).fetchone()
        except sqlite3.OperationalError:
            return None
        return row[0] if row else None

    def state(key: str) -> object:
        try:
            return _state.get(con, key)
        except sqlite3.OperationalError:
            return None
    return {"line": str(state("db_line") or ""),
            "e": int(one("SELECT epoch FROM jrn_meta WHERE id = 1") or 0),
            "i": int(one("SELECT seq FROM sqlite_sequence WHERE name = 'jrn_events'") or 0),
            "cs": int(one("SELECT seq FROM sqlite_sequence WHERE name = 'jrn_counts'") or 0),
            "month": str(state("last_monthly_reset") or ""),
            # журнал гостя, уже перенесённый в эту базу (поле — только когда есть): открытие не кладёт его второй раз
            **moved.read(state)}


def replica_marked(db_path: str) -> tuple[bytes, dict]:
    """Реплика и отметки журнала той же копии: события с номером не больше `i` и
    дельты с номером не больше `cs` в ней уже учтены (снимок `pkg3`)."""
    fd, tmp = tempfile.mkstemp(prefix="rsv-rep-", suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(db_path)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode = DELETE")
                marks = _jrn_marks(dst)
                _strip(dst)
                dst.commit()
                dst.execute("VACUUM")
            finally:
                dst.close()
        finally:
            src.close()
        with open(tmp, "rb") as f:
            return f.read(), marks
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                os.unlink(tmp + suffix)
            except OSError:
                pass


def _tables(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _strip(con) -> None:
    have = _tables(con)
    for t in HISTORY_TABLES:
        if t in have:
            con.execute(f"DELETE FROM {t}")
    if "devices" in have and any(r[1] == "private_key" for r in con.execute("PRAGMA table_info(devices)")):
        con.execute("UPDATE devices SET private_key = NULL")
    # локальные сети и подписи шлюзов основы (dbnames.HOST_TRIMMED — те же колонки журнал не
    # захватывает), строка пары — не резерву (её администратор — участник с ролью и едет со всеми
    # участниками, но без строки пары гостю он никто)
    # эпоха — своя у каждой базы: гость стартует держателем (init_schema заведёт строку)
    # журнал — местный у каждой базы (события, хвост, дельты, принятые пачки)
    trims = [(f"UPDATE {t} SET " + ", ".join(f"{c} = ?" for c in cols), tuple(cols.values()))
             for t, cols in HOST_TRIMMED.items()]
    for sql, args in trims + [(s, ()) for s in (
            "DELETE FROM reserve_peer", "DELETE FROM jrn_meta", "DELETE FROM jrn_events", "DELETE FROM jrn_tail",
            "DELETE FROM jrn_counts", "DELETE FROM jrn_seen", "DELETE FROM jrn_moments",
            # журнал действий и исходы действий — о процессе этого хоста
            "DELETE FROM action_log", "DELETE FROM kernel_idem",
            # ключи API основы у гостя не действуют
            "DELETE FROM api_keys")] + [
            # строки этого хоста в таблицах, где общие не все (привязки не Telegram, код администратора)
            (f"DELETE FROM {t} WHERE NOT ({rows_sql(t)})", ()) for t in ROWS]:
        try:
            con.execute(sql, args)
        except sqlite3.OperationalError:
            pass
    if _state.former(have):
        # состояние лежит общей таблицей прежней раскладки: белый список к ней не применить
        raise BotPartError(_state.OWN_FORMER)
    if _state.present(have):
        _state.keep_only(con, GUEST_STATE)
    if "ui_state" in have:
        pass                                             # меню пользователей — едет


def assert_clean(db_bytes: bytes) -> None:
    """Сторож реплики: истории пусты, закрытых ключей нет, в state — только белый
    список. Не так — BotPartError (сборка не должна пройти молча)."""
    fd, tmp = tempfile.mkstemp(prefix="rsv-chk-", suffix=".db")
    os.close(fd)
    try:
        with open(tmp, "wb") as f:
            f.write(db_bytes)
        con = sqlite3.connect(tmp)
        try:
            have = _tables(con)
            some = [t for t in _state.table_names() if t in have]
            if _state.former(have) or (some and not _state.present(have)):
                # состояние прежней раскладки или не все его таблицы: белый список не проверить
                raise BotPartError(_state.OWN_FORMER)
            for t in HISTORY_TABLES:
                if t in have and con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]:
                    raise BotPartError(f"в реплике осталась история: {t}")
            if "devices" in have and con.execute(
                    "SELECT COUNT(*) FROM devices WHERE private_key IS NOT NULL AND private_key != ''").fetchone()[0]:
                raise BotPartError("в реплике остались закрытые ключи устройств")
            if "api_keys" in have and con.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0]:
                raise BotPartError("в реплике остались ключи API")
            for t in ROWS:
                if t in have and con.execute(f"SELECT COUNT(*) FROM {t} WHERE NOT ({rows_sql(t)})").fetchone()[0]:
                    raise BotPartError(f"в реплике остались строки этого хоста: {t}")
            for key in (_state.all_keys(con) if some else ()):
                if key not in GUEST_STATE or key.startswith(FORBIDDEN_STATE):
                    raise BotPartError(f"в реплике лишний ключ состояния: {key}")
        finally:
            con.close()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def build(db_path: str, conf_dir: str, *, token: str, admin_id: int) -> tuple[dict, bytes]:
    """Часть бота целиком: (настройки и env — часть-JSON, реплика — байты двоичной
    части `db` пакета, seal.DB_PART)."""
    db = replica(db_path)
    assert_clean(db)
    return {"conf": conf_part(conf_dir), "env": env_part(token, admin_id)}, db
