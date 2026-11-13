"""
bot.py — данные пакета вне части VPN: реплика БД (едет двоичной частью `db` пакета,
не внутри JSON), отсев настроек, кэш списков РФ-доступа, живое меню чатов (часть `ui`).

Реплика — согласованный снимок базы (backup API) без таблиц истории и без
того, что резерву не нужно никогда: закрытых ключей устройств, фразы и ключа
бэкапов, ключей слотов и заявок сопряжения, состояния обновлений и самого
резерва, токенов ботов шлюзов. Идентичность едет не вся: участники, их роли,
привязки, общие для пары, и коды приглашений и передачи устройств — да; привязки
`cli:root` и ключей API, сами ключи API и код администратора — нет (на втором
сервере `cli:root` — его root, ключи основы там не действуют, код администратора
живёт минуты и только на своём сервере). Какие строки общие — условие строки
таблицы в реестре (`util/dbnames.ROWS`), одно с журналом и слиянием. Из
`server_state` едут только ключи белого
списка `GUEST_STATE` (пометка `replica` ключа в реестре владения,
`proto/owners.toml`); новый ключ без неё в пакет не попадает — сторож в
тестах это проверяет по реальной базе.

Живое меню и служебные сообщения чатов лежат в хранилище бота рядом с базой, а не в ней:
гостю они едут частью `ui` (`ui_part`) — тем, что прежде ехало строками меню в реплике;
история меню и снимки списков не ехали и не едут.

Настройки — значения из `conf/*.yaml` по таблице пакета (`conftable`, части
собирает `confparts`); строки, похожие на пути, отбрасываются: файловые ключи
резерв ставит сам. Из `reserve.yaml` едут только цифры кворума основы и порт её
ответчика (через Timing — числа известных ключей): гость ведёт её линию теми же
цифрами, что ушли её шлюзам. Номер аккаунта администратора не едет: участники,
роли и привязки — в реплике.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from typing import Any

from awgbot.agent.kernel import state as _state
from awgbot.agent.reserve.package import conftable
from awgbot.common import uihand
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
# Белые списки приёма — из таблицы пакета (conftable.MAP), не своим перечнем.
_CONF = (conftable.AGENT, conftable.BOT)
# файлы настроек, которые процесс открытия кладёт гостю (`conf/<имя>.yaml`): файлы таблицы целиком,
# кроме описания бота — оно едет, но у гостя его не читает никто
CONF_FILES: tuple[str, ...] = tuple(f[:-5] for f, key, part, _tf, _tk in conftable.MAP
                                    if part in _CONF and not key and f.endswith(".yaml") and f != "bot_identity.yaml")
# разделы app.yaml, которые едут (без путей)
APP_SECTIONS: tuple[str, ...] = tuple(dict.fromkeys(key.split(".")[0] for f, key, part, _tf, _tk in conftable.MAP
                                                    if part in _CONF and f == "app.yaml"))
FORBIDDEN_CONF: tuple[str, ...] = ("awg", "network", "docker", "backup", "gateway", "updates", "reserve",
                                   "bot_identity", "dnsmasq_conf", "dnsmasq_service", "conf_dir")
# Ключи app.yaml из запрещённых разделов, которые гостю всё же нужны: без них
# гость не соберёт ссылки и конфигурации пользователей (адрес,
# порт и подсеть — те же, что у основы: клон несёт её интерфейс) и не отличит
# своего протокола. Ровно этот перечень, ничего с путями.
def _guest_keys() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for f, key, part, _tf, _tk in conftable.MAP:
        if part == conftable.GUEST and f == "app.yaml":
            sec, name = key.split(".", 1)
            out[sec] = out.get(sec, ()) + (name,)
    return out


APP_GUEST_KEYS: dict[str, tuple[str, ...]] = _guest_keys()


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


def guest_reserve(conf_dir: str) -> dict:
    """Цифры кворума основы и порт её ответчика (`reserve.quorum`, `reserve.rf_block_minutes`) —
    гостю: на резерве он ведёт её линию теми же цифрами, что ушли её шлюзам документом, а
    раздел reserve целиком в настройки пакета не едет. Через Timing: только известные ключи, числа."""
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


def ui_part(db_path: str) -> dict:
    """Часть `ui`: живое меню и служебные сообщения чатов из хранилища бота при базе (вид
    файла переноса, common/uihand). Хранилища в процессе нет или оно не прочитано —
    пустая часть: гость нарисует меню заново, пакет из-за следов интерфейса не срывается."""
    return uihand.export_at(db_path) or uihand.empty()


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
    дельты с номером не больше `cs` в ней уже учтены (снимок с частью `jrn`)."""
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
            # журнал действий, исходы действий и очередь событий — о процессе этого хоста
            "DELETE FROM action_log", "DELETE FROM kernel_idem", "DELETE FROM ev_outbox",
            # ключи API основы у гостя не действуют
            "DELETE FROM api_keys")] + [
            # строки этого хоста в таблицах, где общие не все (привязки вне условия строки реестра, код администратора)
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
    # строк меню в базе нет (шаг схемы 2 выписал их в хранилище бота): меню едет частью `ui`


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


def build(db_path: str, conf_dir: str, *, token: str) -> tuple[dict, bytes]:
    """Настройки и реплика: (части настроек — `conf.agent`, `conf.bot`, `app_guest`;
    реплика — байты двоичной части `db` пакета, seal.DB_PART)."""
    from awgbot.agent.reserve.package import confparts
    db = replica(db_path)
    assert_clean(db)
    return confparts.build(conf_dir, token), db
