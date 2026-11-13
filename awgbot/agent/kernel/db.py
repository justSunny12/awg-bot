"""db.py — соединение с базой на поток, транзакции и чтение-снимок.

Один объект `Kernel` на процесс. Что ядро не знает и получает обращением:
- `on_connect` — что поставить на каждое новое соединение (запреты записи
  временными триггерами: мимо них из процесса не пишет никто);
- `on_commit` — кому сказать о закоммиченной записи (кэши, отметка пакета).
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Final, Iterator, Sequence

from .errors import SnapshotWriteError

# ── вид транзакции ───────────────────────────────────────────────────────────
# Любая запись в данные пользователей — повод обновить пакет переезда у резерва;
# запись счётчиков (трафик, рукопожатия, отметки опроса) — нет: её пишет
# каждый опрос, и пакет каждые 5 минут был бы маячком. Поэтому писатели
# счётчиков помечают транзакцию «counters», всё прочее — «data»; подписчик
# коммита получает вид внешней транзакции. Внутри вложенных — старшинство
# у «data». Подписчик — лёгкий: отметка в памяти, не запись в базу.
COUNTERS: Final = "counters"
DATA: Final = "data"

BUSY_TIMEOUT_MS: Final = 5000                          # ждать до 5 с, а не падать на locked

_SAVEPOINT: Final = "kernel_snapshot"

# Обращение на новое соединение: True — поставлено, False — рано (схемы ещё
# нет), позвать снова после `rehook()`.
ConnectHook = Callable[[sqlite3.Connection], bool]
CommitHook = Callable[[str], None]


class Kernel:
    """Соединение и транзакции — основание, на котором стоят хранилища модулей."""

    def __init__(self, path: str | Path, *, on_connect: Sequence[ConnectHook] = (),
                 busy_timeout_ms: int = BUSY_TIMEOUT_MS) -> None:
        self.path = str(path)
        self._on_connect = tuple(on_connect)
        self._busy_ms = int(busy_timeout_ms)
        self._local = threading.local()                # соединение на поток; close() подменяет хранилище целиком
        self._txl = threading.local()                  # транзакция потока (глубина, вид, её соединение); close() не подменяет
        self._subs: list[CommitHook] = []
        self._commits = 0
        self._rehook = False

    # ── соединение ───────────────────────────────────────────────────────────

    def conn(self) -> sqlite3.Connection:
        """Соединение, привязанное к текущему потоку. Операции вызываются через
        asyncio.to_thread (пул потоков), поэтому соединение одно на все потоки
        использовать нельзя — sqlite3 не потокобезопасен на одном connection.
        WAL позволяет много читателей + одного писателя через РАЗНЫЕ соединения.
        Внутри транзакции — её соединение, даже если close() уже подменил
        хранилище: новое соединение того же потока ждало бы замок записи,
        который держит его же транзакция (5 с и «database is locked»)."""
        own: sqlite3.Connection | None = getattr(self._txl, "conn", None)
        if own is not None:
            return own
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None and self._rehook and not getattr(self._local, "hooked", False):
            self._hook(conn)                            # соединение открыто до готовой схемы — обращения теперь
        if conn is None:
            conn = sqlite3.connect(self.path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")     # иначе каскады не работают
            conn.execute("PRAGMA journal_mode = WAL")    # параллельное чтение
            # Каноничная пара к WAL: fsync только на чекпоинте, а не на каждом
            # commit. Целостность БД гарантирована при любом сбое; при потере
            # питания пропадают все коммиты, не дошедшие до диска с последнего
            # чекпоинта (выборки трафика восполняет следующий опрос). Что нельзя
            # терять или отдавать наружу раньше диска, пишется под FULL (переход
            # эпохи, пачки счётчиков, барьер перед отправкой журнала паре —
            # jrn_durable). На VPS с медленным диском это главная экономия I/O.
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute(f"PRAGMA busy_timeout = {self._busy_ms}")   # мс
            conn.commit()
            self._local.conn = conn
            self._hook(conn)
        return conn

    def _hook(self, conn: sqlite3.Connection) -> None:
        self._local.hooked = all([fn(conn) for fn in self._on_connect])

    def rehook(self, conn: sqlite3.Connection | None = None) -> None:
        """Схема готова: обращения `on_connect` — заново на это соединение, а
        соединения других потоков, чьи обращения ответили «рано», получат их
        при следующем запросе. До этого слова «рано» не повторяется: иначе
        постановка шла бы на каждом запросе к базе без схемы."""
        target = conn or self.conn()                    # до взвода: conn() не ставит то же самое первым
        self._rehook = True
        self._hook(target)

    def close(self) -> None:
        """Закрыть соединение этого потока и отпустить соединения остальных.
        Операции ходят в базу из пула потоков asyncio.to_thread: соединение
        пула, оставшееся открытым, держит файлы базы, WAL и shm (в эталонах
        экранов с базой на каждый снимок это упиралось в предел открытых
        файлов). Закрывать чужое соединение из этого потока нельзя: поток пула
        может быть внутри запроса на нём — CPython падает (Segmentation fault).
        Поэтому хранилище соединений подменяется целиком: у прежнего не остаётся
        ссылок, кроме как из потока, который сейчас им пользуется, и оно
        закрывается по счётчику ссылок, как только тот закончит; следующий
        запрос любого потока открывает новое соединение. Транзакцию потока
        подмена не задевает: она доживает на своём соединении (оно у неё,
        а не в хранилище), своё же соединение посреди транзакции закрывается
        на выходе из неё."""
        own: sqlite3.Connection | None = getattr(self._txl, "conn", None)
        local, self._local = self._local, threading.local()
        conn: sqlite3.Connection | None = getattr(local, "conn", None)
        if conn is not None:
            local.conn = None
            if conn is own:
                self._txl.close_after = True            # своя транзакция идёт — закроем на выходе из неё
            else:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        del local

    def _leave(self, conn: sqlite3.Connection) -> None:
        """Внешний уровень потока кончился: соединение больше не «её»."""
        self._txl.conn = None
        if getattr(self._txl, "close_after", False):
            self._txl.close_after = False
            try:
                conn.close()
            except sqlite3.Error:
                pass

    # ── вид транзакции и подписчики коммита ──────────────────────────────────

    def note(self, kind: str) -> None:
        """Писатели счётчиков зовут ПОСЛЕ своих записей: запоминаем счётчик
        изменений соединения — всё, что запишут после, считается данными
        (непомеченный писатель ничего не отмечает, но пишет)."""
        if kind == DATA or getattr(self._txl, "kind", None) is None:
            self._txl.kind = kind
        if kind == COUNTERS:
            self._txl.counters_changes = self.conn().total_changes

    def on_commit(self, fn: CommitHook) -> None:
        """fn(kind) — после каждого коммита внешней транзакции, в порядке
        подписки; подписка — навсегда (снимаемый крючок держит сам подписчик)."""
        self._subs.append(fn)

    @property
    def commits(self) -> int:
        """Сколько транзакций закоммичено этим объектом (для тестов и
        самопроверки: такт без изменений обязан стоить ноль коммитов)."""
        return self._commits

    def _committed(self, conn: sqlite3.Connection) -> None:
        self._commits += 1
        kind: str = getattr(self._txl, "kind", None) or DATA
        if kind == COUNTERS and conn.total_changes != getattr(self._txl, "counters_changes", -1):
            kind = DATA                                # после отметки счётчиков писали ещё — это данные
        for fn in tuple(self._subs):
            try:
                fn(kind)
            except Exception:                          # noqa: BLE001 — подписчик не роняет запись
                pass

    # ── транзакция ───────────────────────────────────────────────────────────

    @contextmanager
    def tx(self, *, immediate: bool = False) -> Iterator[sqlite3.Cursor]:
        """Транзакция с поддержкой вложенности: commit/rollback делает только
        внешний уровень. Всё внутри — один атомарный commit (и один fsync
        вместо десятков).

        immediate — замок записи с первой строки (BEGIN IMMEDIATE), а не с
        первой записи: для «прочитал — решил — записал», где решение по
        прочитанному до замка затёрло бы параллельную правку (сроки против
        продления, лимиты против месячного сброса, паузы, перепривязка). Не по
        умолчанию: длинная транзакция опросчика держала бы замок все свои
        чтения. Внутри уже идущей транзакции — без эффекта (её вид решил
        внешний уровень).

        Под снимком транзакция — только чтение: запись в ней (и сама просьба
        о замке записи) — `SnapshotWriteError`."""
        conn = self.conn()
        depth: int = getattr(self._txl, "depth", 0)
        snap: int | None = getattr(self._txl, "snap", None)
        if snap is not None and immediate:
            raise SnapshotWriteError("замок записи под чтением-снимком")
        self._txl.depth = depth + 1
        quiet = -1                                     # total_changes на BEGIN IMMEDIATE
        if depth == 0:
            self._txl.conn = conn
            self._txl.kind = None
            self._txl.counters_changes = -1
            if immediate and not conn.in_transaction:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                except Exception:
                    # замок не взят (database is locked после busy_timeout): глубина — назад, иначе
                    # поток навсегда считал бы себя внутри транзакции — его записи не коммитили бы
                    # никогда, а первая держала бы замок записи до перезапуска процесса
                    self._txl.depth = depth
                    self._txl.conn = None
                    raise
                quiet = conn.total_changes
        cur = conn.cursor()
        try:
            yield cur
            if snap is not None and conn.total_changes != snap:
                raise SnapshotWriteError("запись под чтением-снимком")
            if depth == 0 and conn.in_transaction and conn.total_changes == quiet:
                conn.commit()                          # замок взят, писать не пришлось — только отпустить
            # Коммитим только если что-то писали: пустая транзакция (такт без
            # изменений) не должна стоить ни fsync, ни сброса кэшей подписчиков.
            elif depth == 0 and conn.in_transaction:
                conn.commit()
                self._committed(conn)
        except Exception:
            if depth == 0:
                conn.rollback()
            raise
        finally:
            self._txl.depth = depth
            cur.close()
            if depth == 0:
                self._leave(conn)

    # ── чтение-снимок ────────────────────────────────────────────────────────

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Читающая транзакция потока: всё прочитанное внутри — состояние базы
        на вход, сколько бы ни писали другие потоки (пачка чтений одного
        экрана не видит половину чужой записи).

        Запись под снимком — ошибка программиста (`SnapshotWriteError`): она
        откатывается и не коммитится никогда. Снимок в снимке — тот же снимок.
        Снимок внутри транзакции читает на её соединении и потому видит её
        записи; писать под ним так же нельзя. Транзакция внутри снимка —
        вложенная и только читает (см. `tx`)."""
        conn = self.conn()
        depth: int = getattr(self._txl, "depth", 0)
        if getattr(self._txl, "snap", None) is not None:
            self._txl.depth = depth + 1
            try:
                yield
            finally:
                self._txl.depth = depth
            return
        if depth == 0 and conn.in_transaction:
            # запись мимо tx() ещё не закоммичена: BEGIN не встанет, а откат снимка унёс бы и её
            raise SnapshotWriteError("чтение-снимок поверх незакоммиченной записи соединения")
        saved = conn.in_transaction                    # транзакция потока уже писала — точка возврата вместо BEGIN
        self._txl.depth = depth + 1
        if depth == 0:
            self._txl.conn = conn
        try:
            if saved:
                conn.execute(f"SAVEPOINT {_SAVEPOINT}")
            else:
                conn.execute("BEGIN")
                # отложенный BEGIN берёт состояние базы только первым чтением — берём его сразу,
                # иначе «на вход» значило бы «на первый запрос вызывающего»
                conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        except Exception:
            self._txl.depth = depth                    # как при отказе замка: поток не остаётся «внутри»
            if not saved and conn.in_transaction:
                conn.rollback()
            if depth == 0:
                self._txl.conn = None
            raise
        mark = conn.total_changes
        self._txl.snap = mark
        failed = False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            wrote = conn.total_changes != mark
            self._txl.snap = None
            self._txl.depth = depth
            try:
                if not saved:
                    if conn.in_transaction:
                        conn.rollback()                # чтение кончилось; запись под снимком уходит с ним
                elif conn.in_transaction:
                    if wrote:
                        conn.execute(f"ROLLBACK TO {_SAVEPOINT}")
                    conn.execute(f"RELEASE {_SAVEPOINT}")
            except sqlite3.Error:
                if not failed:
                    raise
            finally:
                if depth == 0:
                    self._leave(conn)
            if wrote and not failed:
                raise SnapshotWriteError("запись под чтением-снимком")
