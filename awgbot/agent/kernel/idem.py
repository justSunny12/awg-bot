"""idem.py — исходы действий под ключом идемпотентности, в базе.

Тот же договор, что у хранилища в памяти (`proto.idem.IdemStore`), но исход
переживает перезапуск: повторное нажатие после перезапуска агента не
исполняет действие второй раз.

Запись живёт в двух состояниях. «Исполняется» ставит `begin` — до вызова
метода, своей транзакцией; исход пишет `finish` — после метода, отдельной
транзакцией: действие несёт свои транзакции, и общей с ним у исхода нет. Окно
между ними закрывает правило «исход неизвестен»: запись «исполняется»,
оставшаяся от прежнего процесса, читается как отказ `failed{why: interrupted}`
— действие могло исполниться, могло нет, и второй раз под тем же ключом его
исполнять нельзя. Своя «исполняется» — `busy{why: running}`, как и в памяти.

Чей процесс занял ключ, говорит метка `boot`: у каждого объекта хранилища
своя. Базу агента открывает один процесс агента; второй живой процесс на той
же базе читал бы исполняющиеся записи первого как прерванные.

Ключ диспетчера — «<актор>|<ключ клиента>» (`proto.dispatch`): актор записи — до первой `|`; ключ без
неё актора не называет и идёт только под потолок класса.

Время — часы хоста, секунды эпохи: монотонные часы перезапуск не переживают.

Записи хранилища — под именем владельца ядра (`db.KERNEL`): каждое действие пишет сюда дважды, и
безымянная запись будила бы каждым действием все такты, ждущие записей модулей.
"""
from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import threading
import time
from typing import Callable, Final

from awgbot.proto.errors import ApiError
from awgbot.proto.idem import Outcome

from .db import KERNEL, Kernel
from .errors import WriteBusy

log = logging.getLogger("awgbot.kernel")

TTL_S: Final = 24 * 3600                # сколько помнится ключ
SCOPE_MAX: Final = 50_000               # записей на класс клиента: все акторы класса делят потолок
# записей одного актора внутри класса. Заполненный класс вытесняет старейшие завершённые записи любого
# актора, и один актор, частящий новыми ключами, отнимал бы у остальных повтор их действий; со своим
# потолком он вытесняет только свои, а класс заполнят не меньше восьми акторов разом
ACTOR_MAX: Final = SCOPE_MAX // 8
CHECK_EVERY: Final = 256                # потолок сверяется не каждым вызовом: счёт строк — обход индекса
PURGE_BATCH: Final = 500                # строк за один DELETE уборки

RUN: Final = "run"
DONE: Final = "done"
INTERRUPTED: Final = "interrupted"      # кодовое слово причины: исход действия прежнего процесса неизвестен


class DbIdem:
    """Хранилище исходов в таблице `kernel_idem`."""

    def __init__(self, kernel: Kernel, *, clock: Callable[[], float] = time.time, ttl: int = TTL_S,
                 limit: int = SCOPE_MAX, actor_limit: int = ACTOR_MAX, check_every: int = CHECK_EVERY) -> None:
        self._kernel: Final = kernel
        self._clock: Final = clock
        self._ttl: Final = int(ttl)
        self._limit: Final = int(limit)
        self._actor_limit: Final = int(actor_limit)
        self._check_every: Final = max(1, int(check_every))
        self._boot: Final = secrets.token_hex(8)
        self._lock: Final = threading.Lock()
        self._since: dict[tuple[str, str], int] = {}  # (область, актор; "" — вся) → занято с последней сверки
        # ключи, которые `drop` не снял из базы (замок записи занят): действие не исполнено, ключ свободен — запись
        # «исполняется» снимает следующий `begin`, а не правило «прерванное» после перезапуска
        self._freed: set[tuple[str, str]] = set()

    # ── договор диспетчера ───────────────────────────────────────────────────

    def begin(self, scope: str, key: str, print_: str) -> Outcome | None:
        now = int(self._clock())
        # Замок записи с первой строки: «прочитал — решил — занял» двух потоков с одним
        # ключом иначе занял бы ключ дважды. Запись служебная (рамка счётчиков): не повод считать данные
        # пользователей изменившимися. Замок не взят — действие не начато, повтор безопасен: «занято», а не сбой.
        freed: list[tuple[str, str]] = []
        try:
            return self._begin(scope, key, print_, now, freed)
        except BaseException as e:
            with self._lock:
                self._freed.update(freed)                   # транзакция не прошла — снимет следующий `begin`
            if isinstance(e, WriteBusy):
                raise ApiError("busy", {"retry": True, "why": "db"}) from None
            raise

    def _begin(self, scope: str, key: str, print_: str, now: int, freed: list[tuple[str, str]]) -> Outcome | None:
        with self._kernel.tx(immediate=True, owner=KERNEL, counters=True) as cur:
            # Свободные ключи берутся уже под замком записи и сразу уходят из перечня: взятые до замка, они могли
            # быть заняты заново другим потоком, и его строка «исполняется» ушла бы вместо застрявшей
            with self._lock:
                freed.extend(self._freed)
                self._freed.clear()
            for f_scope, f_key in freed:
                cur.execute("DELETE FROM kernel_idem WHERE scope = ? AND key = ? AND state = ? AND boot = ?",
                            (f_scope, f_key, RUN, self._boot))
            row = cur.execute("SELECT print, state, boot, outcome, expires FROM kernel_idem "
                              "WHERE scope = ? AND key = ?", (scope, key)).fetchone()
            mine = row is not None and row["state"] == RUN and row["boot"] == self._boot
            if row is not None and (mine or row["expires"] > now):     # своя исполняющаяся не истекает
                if row["print"] != print_:
                    raise ApiError("conflict", {"why": "idem"})
                if mine:
                    raise ApiError("busy", {"retry": True, "why": "running"})
                if row["state"] == DONE:
                    return _load(row["outcome"])
                kept = Outcome(error=("failed", {"why": INTERRUPTED}))
                # прерванная становится завершённой с этим исходом: следующий повтор читает уже её
                cur.execute("UPDATE kernel_idem SET state = ?, outcome = ? WHERE scope = ? AND key = ?",
                            (DONE, _dump(kept), scope, key))
                return kept
            actor, cut, _ = key.partition("|")
            if cut:
                # «<актор>|» … «<актор>}»: ключи актора — отрезок индекса (scope, key), `}` следует за `|`
                self._room(cur, scope, actor, "AND key >= ? AND key < ?", (f"{actor}|", f"{actor}}}"),
                           now, self._actor_limit)
            self._room(cur, scope, "", "", (), now, self._limit)
            cur.execute("INSERT OR REPLACE INTO kernel_idem (scope, key, print, state, boot, outcome, at, expires) "
                        "VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                        (scope, key, print_, RUN, self._boot, now, now + self._ttl))
        return None

    def finish(self, scope: str, key: str, outcome: Outcome) -> None:
        with self._kernel.tx(owner=KERNEL, counters=True) as cur:
            cur.execute("UPDATE kernel_idem SET state = ?, outcome = ? "
                        "WHERE scope = ? AND key = ? AND state = ? AND boot = ?",
                        (DONE, _dump(outcome), scope, key, RUN, self._boot))

    def drop(self, scope: str, key: str) -> None:
        """Действие не исполнено — ключ свободен. Снимается только своя
        исполняющаяся запись: завершённый исход отказ повтора не стирает. Замок записи занят — ключ
        свободен всё равно (запись снимет следующий `begin`): иначе диспетчер счёл бы неисполненное действие
        исполненным без записанного исхода, и повтор получил бы `failed{interrupted}`."""
        try:
            with self._kernel.tx(owner=KERNEL, counters=True) as cur:
                cur.execute("DELETE FROM kernel_idem WHERE scope = ? AND key = ? AND state = ? AND boot = ?",
                            (scope, key, RUN, self._boot))
        except WriteBusy:
            with self._lock:
                self._freed.add((scope, key))
            return
        with self._lock:
            self._freed.discard((scope, key))

    # ── потолок области ──────────────────────────────────────────────────────

    def _room(self, cur: sqlite3.Cursor, scope: str, actor: str, where: str, args: tuple[str, ...], now: int,
              limit: int) -> None:
        """Место под новый ключ в области (`actor` — у ключей одного актора: `where` и `args` их
        отбирают). Сначала уходят истёкшие, затем старейшие завершённые (перерост и восьмая часть
        потолка); исполняющиеся своего процесса не вытесняются никогда — места нет, значит `busy`."""
        mark = (scope, actor)
        with self._lock:
            since = self._since.get(mark)
            due = since is None or since + 1 >= self._check_every
            if not due:
                self._since[mark] = (since or 0) + 1
                return
        rows = f"scope = ? {where}"
        if self._count(cur, rows, (scope, *args)) >= limit:
            cur.execute(f"DELETE FROM kernel_idem WHERE {rows} AND expires <= ? AND NOT (state = ? AND boot = ?)",
                        (scope, *args, now, RUN, self._boot))
            over = self._count(cur, rows, (scope, *args)) - limit
            if over >= 0:
                # между сверками область перерастает потолок — уходит перерост и ещё восьмая часть потолка
                cur.execute("DELETE FROM kernel_idem WHERE scope = ? AND key IN ("
                            f"SELECT key FROM kernel_idem WHERE {rows} AND state = ? ORDER BY at LIMIT ?)",
                            (scope, scope, *args, DONE, over + max(1, limit // 8)))
            if self._count(cur, rows, (scope, *args)) >= limit:
                # счётчик не сбрасывается: следующий вызов сверит потолок снова
                raise ApiError("busy", {"retry": True, "why": "in_flight"})
        with self._lock:
            self._since[mark] = 0

    @staticmethod
    def _count(cur: sqlite3.Cursor, rows: str, args: tuple[str, ...]) -> int:
        return int(cur.execute(f"SELECT COUNT(*) FROM kernel_idem WHERE {rows}", args).fetchone()[0])

    # ── уборка ───────────────────────────────────────────────────────────────

    def purge(self, *, batch: int = PURGE_BATCH) -> int:
        """Убрать истёкшие записи пачками, каждая — своей транзакцией (замок
        записи не держится на всю уборку). Исполняющиеся своего процесса
        остаются. Возвращает, сколько убрано. Зовёт такт ядра."""
        now = int(self._clock())
        size = max(1, int(batch))
        total = 0
        while True:
            with self._kernel.tx(owner=KERNEL, counters=True) as cur:
                due = "expires <= ? AND NOT (state = ? AND boot = ?)"
                removed = 0
                # сначала чтение: оператор записи открыл бы транзакцию и коммит, даже не найдя строк
                if cur.execute(f"SELECT 1 FROM kernel_idem WHERE {due} LIMIT 1", (now, RUN, self._boot)).fetchone():
                    cur.execute("DELETE FROM kernel_idem WHERE (scope, key) IN ("
                                f"SELECT scope, key FROM kernel_idem WHERE {due} LIMIT ?)",
                                (now, RUN, self._boot, size))
                    removed = int(cur.rowcount)
            total += removed
            if removed < size:
                return total


def _dump(outcome: Outcome) -> str:
    body: dict[str, object]
    if outcome.error is not None:
        body = {"error": [outcome.error[0], outcome.error[1]]}
    else:
        body = {"result": outcome.result}
    try:
        return json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        # действие исполнено, а исход не записать: повтор обязан получить отказ, а не второе исполнение
        log.error("исход действия не записывается в хранилище: %s", type(outcome.result).__name__)
        return json.dumps({"error": ["internal", {"why": "idem_outcome"}]})


def _load(text: object) -> Outcome:
    try:
        body = json.loads(str(text))
        if "error" in body:
            name, data = body["error"]
            return Outcome(error=(str(name), dict(data)))
        return Outcome(result=body["result"])
    except (TypeError, ValueError, KeyError):
        log.error("исход действия в хранилище не разобран")
        return Outcome(error=("internal", {"why": "idem_outcome"}))
