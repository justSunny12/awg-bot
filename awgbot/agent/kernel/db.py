"""db.py — соединение с базой на поток, транзакции, чтение-снимок, сторож записи, подписчики коммита.

Договорная поверхность ядра: то, чем пользуются хранилища модулей (`storebase.Store`), шов
состояния, планировщик и провод: соединение на поток, WAL, вложенность транзакций, вид
«данные/счётчики», снимок под точкой сохранения, владелец транзакции (`tx(owner=…)`,
`Commit.owners`), обратный вызов «соединение открыто» после сборки (`on_connect`), действие после
коммита (`after_commit`), перевод отказа сторожа записи в `WriteHeld` и согласованный снимок в файл
(`copy_to`).

Что ядро узнаёт об отказе записи. В `tx()` любого уровня перехватывается
`sqlite3.IntegrityError`, чьё сообщение РАВНО `GUARD_TOKEN` и `sqlite_errorname ==
"SQLITE_CONSTRAINT_TRIGGER"` (сработал `RAISE` в триггере; нарушения уникальности, ключа и
связи дают другие имена): внешняя транзакция откатывается, как при любом исключении, затем
`raise WriteHeld() from e`. Это единственное сравнение текста ошибки базы в дереве — равенство
константе ядра. Триггер ставит владелец сторожа (журнал резерва) через `on_connect` с токеном
отсюда.

Чья транзакция закоммичена. Хранилище модуля открывает транзакцию под именем своего модуля
(`Store(kernel, module="slots")` → `tx(owner="slots")`), шов состояния — под именем владельца
таблицы. На каждый внешний уровень ядро собирает имена владельцев, под чьей рамкой счётчик
изменений соединения вырос (`total_changes` на входе и выходе рамки — тем же приёмом, что
отметка «счётчики»), и отдаёт их подписчикам коммита в `Commit.owners`. Транзакция без имени
владельца (оператор всей базы: журнал, слияние, шаг схемы) — `owners` пуст: «писал неизвестно
кто», планировщик будит всех, кто назвал `wake`. Так же и транзакция, где кроме рамок владельцев
писала рамка без имени: её запись ничья.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Final, Iterator, Literal

from .errors import SnapshotWriteError, WriteHeld

log = logging.getLogger("awgbot.kernel")

# ── вид транзакции ───────────────────────────────────────────────────────────
# Любая запись в данные пользователей — повод обновить пакет переезда у резерва;
# запись счётчиков (трафик, рукопожатия, отметки опроса) — нет: её пишет
# каждый опрос, и пакет каждые 5 минут был бы маячком. Поэтому писатели
# счётчиков помечают транзакцию «counters», всё прочее — «data»; подписчик
# коммита получает вид внешней транзакции. Внутри вложенных — старшинство
# у «data»; запись после отметки счётчиков — «data». Подписчик — лёгкий:
# отметка в памяти, не запись в базу.
COUNTERS: Final = "counters"
DATA: Final = "data"
TxKind = Literal["counters", "data"]

BUSY_TIMEOUT_MS: Final = 5000                  # ждать замок до 5 с, а не падать на locked

# Имя владельца служебных записей самого ядра (исходы действий, журнал действий): их коммит назван, а не
# «писал неизвестно кто», и такты, ждущие записей модулей (`wake`), не будит — ядро в `wake` не называют.
KERNEL: Final = "kernel"

# Точное сообщение, которым временный триггер сторожа записи отвергает запись:
# RAISE(ABORT, 'awg:write_held'). Идентификатор, не слова.
GUARD_TOKEN: Final = "awg:write_held"
_GUARD_ERRNAME: Final = "SQLITE_CONSTRAINT_TRIGGER"

_SAVEPOINT: Final = "kernel_snapshot"

# Обращение на новое соединение: True — поставлено, False — рано (схемы ещё нет), позвать снова
# после `rehook()`.
ConnectHook = Callable[[sqlite3.Connection], bool]


@dataclass(frozen=True)
class Commit:
    """Закоммичена внешняя транзакция потока: её вид и модули, писавшие в ней (пусто —
    оператор всей базы без имени владельца)."""
    kind: TxKind
    owners: frozenset[str]


CommitHook = Callable[[Commit], None]


def _held(e: BaseException) -> bool:
    """Отказ сторожа записи: ровно токен ядра и имя расширенного кода «сработал RAISE в триггере»."""
    return (isinstance(e, sqlite3.IntegrityError) and str(e) == GUARD_TOKEN
            and getattr(e, "sqlite_errorname", "") == _GUARD_ERRNAME)


class Kernel:
    """Соединение и транзакции — основание, на котором стоят хранилища модулей. Один объект на
    процесс (одна сборка на базу)."""

    def __init__(self, path: str | Path, *, busy_timeout_ms: int = BUSY_TIMEOUT_MS) -> None:
        """Обратные вызовы соединения — не аргументом конструктора, а
        `on_connect`: их ставят конструкторы модулей-владельцев до первого обращения к данным."""
        self._path: Final = str(path)
        self._busy_ms: Final = int(busy_timeout_ms)
        self._hooks: list[ConnectHook] = []
        self._hooks_lock: Final = threading.Lock()
        self._local = threading.local()                # соединение на поток; close() подменяет хранилище целиком
        self._txl = threading.local()                  # транзакция потока (глубина, вид, её соединение); close() не подменяет
        self._subs: list[CommitHook] = []
        self._commits = 0
        self._rehooks = 0                              # сколько раз схема объявлена готовой: «рано» пробуется снова

    @property
    def path(self) -> str:
        """Путь к файлу базы — операторам всей базы (снимок, слияние)."""
        return self._path

    # ── соединение ───────────────────────────────────────────────────────────

    def conn(self) -> sqlite3.Connection:
        """Соединение, привязанное к текущему потоку. Операции вызываются из пула потоков,
        поэтому соединение одно на все потоки использовать нельзя — sqlite3 не потокобезопасен
        на одном connection. WAL позволяет много читателей + одного писателя через РАЗНЫЕ
        соединения. Внутри транзакции — её соединение, даже если close() уже подменил
        хранилище: новое соединение того же потока ждало бы замок записи, который держит его же
        транзакция (5 с и «database is locked»)."""
        own: sqlite3.Connection | None = getattr(self._txl, "conn", None)
        if own is not None:
            return own
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")     # иначе каскады не работают
            conn.execute("PRAGMA journal_mode = WAL")    # параллельное чтение
            # Каноничная пара к WAL: fsync только на чекпоинте, а не на каждом commit.
            # Целостность БД гарантирована при любом сбое; при потере питания пропадают
            # коммиты, не дошедшие до диска с последнего чекпоинта (выборки трафика
            # восполняет следующий опрос). Что нельзя терять или отдавать наружу раньше
            # диска, пишется под FULL (переход эпохи, пачки счётчиков, барьер перед
            # отправкой журнала паре). На VPS с медленным диском это главная экономия I/O.
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute(f"PRAGMA busy_timeout = {self._busy_ms}")   # мс
            conn.commit()
            self._local.conn = conn
            self._local.tried = {}
            self._local.done = -1
        self._hook(conn)
        return conn

    def _hook(self, conn: sqlite3.Connection) -> None:
        """Обращения `on_connect`, которых это соединение ещё не получило: новое — сразу,
        ответившее «рано» — после следующего `rehook()`."""
        if getattr(self._local, "done", -1) == len(self._hooks):
            return                                     # все обращения поставлены — частый путь каждого запроса
        tried: dict[int, int] = getattr(self._local, "tried", {})
        with self._hooks_lock:
            hooks = tuple(enumerate(self._hooks))
        for i, fn in hooks:
            mark = tried.get(i)
            if mark == -1 or (mark is not None and mark >= self._rehooks):
                continue
            tried[i] = -1 if fn(conn) else self._rehooks
        self._local.tried = tried
        self._local.done = sum(1 for v in tried.values() if v == -1)

    def on_connect(self, fn: ConnectHook) -> None:
        """Обратный вызов «соединение открыто» (временные триггеры сторожа записи): зовёт
        конструктор модуля-владельца до первого обращения к данным; уже открытые соединения
        получат его при следующем запросе."""
        with self._hooks_lock:
            self._hooks.append(fn)

    def rehook(self, conn: sqlite3.Connection | None = None) -> None:
        """Схема готова: обращения `on_connect`, ответившие «рано», — заново на это соединение, а
        соединения других потоков получат их при следующем запросе. До этого слова «рано» не
        повторяется: иначе постановка шла бы на каждом запросе к базе без схемы."""
        self._rehooks += 1
        self._local.done = -1
        if conn is None:
            self.conn()
        else:
            self._hook(conn)

    def close(self) -> None:
        """Закрыть соединение этого потока и отпустить соединения остальных. Соединение пула,
        оставшееся открытым, держит файлы базы, WAL и shm. Закрывать чужое соединение из этого
        потока нельзя: поток пула может быть внутри запроса на нём — CPython падает. Поэтому
        хранилище соединений подменяется целиком: у прежнего не остаётся ссылок, кроме как из
        потока, который сейчас им пользуется, и оно закрывается по счётчику ссылок, как только тот
        закончит; следующий запрос любого потока открывает новое соединение. Транзакцию потока
        подмена не задевает: она доживает на своём соединении, своё же соединение посреди
        транзакции закрывается на выходе из неё."""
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

    def note(self, kind: TxKind) -> None:
        """Писатели счётчиков зовут ПОСЛЕ своих записей: запоминаем счётчик изменений
        соединения — всё, что запишут после, считается данными (непомеченный писатель ничего
        не отмечает, но пишет)."""
        if kind == DATA or getattr(self._txl, "kind", None) is None:
            self._txl.kind = kind
        if kind == COUNTERS:
            self._txl.counters_changes = self.conn().total_changes

    def on_commit(self, fn: CommitHook) -> None:
        """`fn(commit)` — после каждого коммита внешней транзакции, в порядке подписки; подписка
        навсегда; подписчик лёгкий (отметка в памяти), исключение подписчика запись не роняет.
        Подписчики — планировщик (`Sched.committed`: «разбудить такт») и пакет резерва."""
        self._subs.append(fn)

    def after_commit(self, fn: Callable[[], None]) -> None:
        """Исполнить `fn` после коммита текущей внешней транзакции потока, в том же потоке; вне
        транзакции — сразу; откат — не исполнять. Внутри чтения-снимка (вне транзакции записи) — при
        выходе из снимка без ошибки. Отказ `fn` — строка журнала, коммит не отменяется (так доступ
        адреса в ядре меняется после записи причин блокировки)."""
        if getattr(self._txl, "depth", 0) == 0:
            self._after_one(fn)
            return
        self._txl.after.append(fn)

    def after_rollback(self, fn: Callable[[], None]) -> None:
        """Исполнить `fn`, если текущая внешняя транзакция потока откатится (исключение внутри неё или отказ
        самого коммита), — в том же потоке, сразу после отката, в порядке, обратном записи; коммит — не исполнять;
        вне транзакции — ничего (откатывать нечего). Для отметок в памяти процесса, поставленных внутри
        транзакции: откат базы их сам не снимет. Отказ `fn` — строка журнала, исключение отката идёт дальше."""
        if getattr(self._txl, "depth", 0) > 0:
            self._txl.undo.append(fn)

    @staticmethod
    def _after_one(fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:                              # noqa: BLE001 — действие после коммита запись не отменяет
            log.exception("действие после коммита не исполнено")

    @property
    def commits(self) -> int:
        """Сколько транзакций закоммичено этим объектом (для тестов и самопроверки: такт без
        изменений обязан стоить ноль коммитов)."""
        return self._commits

    def _committed(self, conn: sqlite3.Connection) -> None:
        self._commits += 1
        kind: TxKind = getattr(self._txl, "kind", None) or DATA
        if kind == COUNTERS and conn.total_changes != getattr(self._txl, "counters_changes", -1):
            kind = DATA                                # после отметки счётчиков писали ещё — это данные
        owners = frozenset() if self._txl.stray else frozenset(self._txl.owners)
        commit = Commit(kind, owners)
        for fn in tuple(self._subs):
            try:
                fn(commit)
            except Exception:                          # noqa: BLE001 — подписчик не роняет запись
                log.exception("подписчик коммита")

    # ── транзакция ───────────────────────────────────────────────────────────

    def tx(self, *, immediate: bool = False, owner: str = "") -> AbstractContextManager[sqlite3.Cursor]:
        """Транзакция с поддержкой вложенности: commit/rollback делает только внешний уровень.
        Всё внутри — один атомарный commit (и один fsync вместо десятков).

        `immediate` — замок записи с первой строки (BEGIN IMMEDIATE), а не с первой записи: для
        «прочитал — решил — записал». Не по умолчанию: длинная транзакция опросчика держала бы
        замок все свои чтения. Внутри уже идущей транзакции — без эффекта; при отказе замка
        глубина возвращается (поток не остаётся «внутри»). `owner` — имя модуля, под чьей рамкой
        идёт запись (для `Commit.owners`). Отказ сторожа записи — откат и `errors.WriteHeld`.

        Под снимком транзакция — только чтение: запись в ней (и сама просьба о замке записи) —
        `SnapshotWriteError`."""
        return self._tx(immediate, owner)

    def _begin_marks(self, conn: sqlite3.Connection) -> None:
        """Отметки внешнего уровня потока: вид, владельцы, действия после коммита."""
        self._txl.kind = None
        self._txl.counters_changes = -1
        self._txl.owners = set()
        self._txl.owned = 0                            # изменений под рамками владельцев (внешними из них)
        self._txl.owner_depth = 0
        self._txl.stray = False
        self._txl.after = []
        self._txl.undo = []
        self._txl.start = conn.total_changes

    @contextmanager
    def _tx(self, immediate: bool, owner: str) -> Iterator[sqlite3.Cursor]:
        conn = self.conn()
        depth: int = getattr(self._txl, "depth", 0)
        snap: int | None = getattr(self._txl, "snap", None)
        if snap is not None and immediate:
            raise SnapshotWriteError("замок записи под чтением-снимком")
        self._txl.depth = depth + 1
        after: list[Callable[[], None]] = []
        if depth == 0:
            self._txl.conn = conn
            self._begin_marks(conn)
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
        framed = bool(owner) and self._txl.owner_depth == 0
        if owner:
            self._txl.owner_depth += 1
        entered = conn.total_changes
        cur = conn.cursor()
        try:
            try:
                yield cur
            except Exception as e:
                if _held(e):
                    raise WriteHeld() from e
                raise
            if snap is not None and conn.total_changes != snap:
                raise SnapshotWriteError("запись под чтением-снимком")
            grew = conn.total_changes - entered
            if owner and grew > 0:
                self._txl.owners.add(owner)
            if framed:
                self._txl.owned += grew
            if depth == 0:
                if conn.total_changes - self._txl.start > self._txl.owned:
                    self._txl.stray = True             # писали и вне рамок владельцев — запись ничья
                if conn.in_transaction and conn.total_changes == self._txl.start:
                    # Ни одна строка не изменилась: замок взят, а писать не пришлось, либо оператор записи
                    # не нашёл строк (он тоже открывает транзакцию) — только отпустить. Такт без изменений
                    # не стоит ни коммита для подписчиков, ни сброса их кэшей, ни побудки чужих тактов.
                    conn.commit()
                elif conn.in_transaction:
                    try:
                        conn.commit()
                    except sqlite3.IntegrityError as e:     # отложенный триггер сторожа на коммите
                        if _held(e):
                            raise WriteHeld() from e
                        raise
                    self._committed(conn)
                after, self._txl.after = self._txl.after, []
        except BaseException:
            if depth == 0:
                self._txl.after = []
                undo, self._txl.undo = self._txl.undo, []
                if conn.in_transaction:
                    conn.rollback()
                for fn in reversed(undo):
                    try:
                        fn()
                    except Exception:                  # noqa: BLE001 — действие после отката причину отката не заслоняет
                        log.exception("действие после отката не исполнено")
            raise
        finally:
            if owner:
                self._txl.owner_depth -= 1
            self._txl.depth = depth
            cur.close()
            if depth == 0:
                self._leave(conn)
        # Действия после коммита — когда поток уже ВНЕ транзакции: их собственная `tx()` — настоящая
        # (с замком и коммитом), а не «вложенная» в закрытую, чья запись осталась бы незакоммиченной и
        # держала бы замок записи. Сюда доходит только успешный выход внешнего уровня.
        for fn in after:
            self._after_one(fn)

    # ── на диск ──────────────────────────────────────────────────────────────

    def to_disk(self) -> None:
        """Всё, что зафиксировано в базе к этому мигу, — на диск. База живёт в WAL под `synchronous = NORMAL`:
        обычный коммит переживает перезапуск процесса, но не пропажу питания хоста, пока не пройдёт чекпоинт.
        Здесь — своя пустая транзакция под `FULL` (номер схемы переписывается тем же значением): её коммит
        синхронизирует журнал WAL целиком, вместе с кадрами прежних коммитов всех потоков. Зовут перед словом,
        которое обещает другой стороне записанное: сначала своя фиксация, потом `to_disk()`, потом слово.
        Подписчиков коммита не будит: данных не меняет. Уровень сохранности SQLite внутри транзакции не меняет —
        вызов из потока с открытой транзакцией — ошибка (`RuntimeError`); под чтением-снимком —
        `SnapshotWriteError`."""
        if getattr(self._txl, "snap", None) is not None:
            raise SnapshotWriteError("запись на диск под чтением-снимком")
        conn = self.conn()
        if getattr(self._txl, "depth", 0) or conn.in_transaction:
            raise RuntimeError("to_disk внутри транзакции")
        conn.execute("PRAGMA synchronous = FULL")
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
                conn.execute(f"PRAGMA user_version = {version}")
                conn.commit()
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
        finally:
            conn.execute("PRAGMA synchronous = NORMAL")

    # ── чтение-снимок────────────────────────────────────────────────────────

    def snapshot(self) -> AbstractContextManager[None]:
        """Читающая транзакция потока: всё прочитанное внутри — состояние базы на вход, сколько
        бы ни писали другие потоки (пачка чтений одного экрана не видит половину чужой записи).

        Запись под снимком — ошибка программиста (`SnapshotWriteError`): она откатывается и не
        коммитится никогда. Снимок в снимке — тот же снимок. Снимок внутри транзакции читает на
        её соединении и потому видит её записи; писать под ним так же нельзя. Транзакция внутри
        снимка — вложенная и только читает (см. `tx`)."""
        return self._snapshot()

    @contextmanager
    def _snapshot(self) -> Iterator[None]:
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
            self._begin_marks(conn)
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
        after: list[Callable[[], None]] = []
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            wrote = conn.total_changes != mark
            self._txl.snap = None
            self._txl.depth = depth
            if depth == 0:
                after, self._txl.after = self._txl.after, []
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
        # Снимок записи не коммитит, но действие, названное под ним (сигнал интерфейсам из пачки чтений),
        # — не запись: оно исполняется на выходе, когда поток уже вне снимка, а не теряется со списком.
        # Снимок внутри транзакции копит действия в её список — их исполнит её коммит.
        for fn in after:
            self._after_one(fn)

    # ── снимок в файл ────────────────────────────────────────────────────────

    def copy_to(self, path: str | Path) -> None:
        """Согласованный снимок базы в файл (резервное копирование SQLite) — снятию копии
        (`backups`) и пакету резерва. Файл создаётся с правами 0600; уже есть — `FileExistsError`.
        Снимок читает своим соединением: транзакция потока в него не попадает недописанной."""
        target = str(path)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        try:
            src = sqlite3.connect(self._path)
            try:
                src.execute(f"PRAGMA busy_timeout = {self._busy_ms}")
                dst = sqlite3.connect(target)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            os.chmod(target, 0o600)
        except BaseException:
            try:
                os.unlink(target)
            except OSError:
                pass
            raise


__all__ = ["BUSY_TIMEOUT_MS", "COUNTERS", "Commit", "CommitHook", "ConnectHook", "DATA", "GUARD_TOKEN", "KERNEL",
           "Kernel", "TxKind"]
