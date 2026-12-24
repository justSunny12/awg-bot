"""actlog.py — журнал действий: кто, что, когда изменил и чем кончилось.

Строку пишет диспетчер после действия с последствиями для данных (`on_act`): актор, операция,
цель, исход и идентификатор запроса. Аргументов действия в строке нет —
среди них бывают ключи, пароли и токены; цель называет функция `target_of`,
которую даёт сборка агента по правилам операций (из аргументов она берёт
только номер ресурса, названного правилом).

Не пишутся: чтения и действия без последствий для данных — помеченные в договоре
`@act(journal=False)`: замер, проверка, проба связи, обновление показа, отметка «на связи» или
«написал боту», служебное подтверждение доставки (их диспетчер сюда не приводит; отказ такого
действия в праве `denied` приводит — чужая попытка остаётся следом, правило — `proto.ops.journaled`);
действия самого агента (`system:*` — такты и автоматы: журнал отвечает на вопрос «кто из людей и
клиентов это сделал»), повтор действия под уже исполненным ключом
идемпотентности (второй раз оно не исполнялось) и такты интерфейса от себя
(`adapter:*`). Действие, исполненное без перемен (то же значение), пишется, как любое исполненное.
Пишутся только акторы-люди: `telegram:*` и `cli:*`.

Срок хранения — настройка в днях, её читает сборка и передаёт уборке; потолок
числа строк — константа: журнал растёт от действий клиентов, и без потолка
его размер решал бы клиент. Уборку зовёт такт ядра. Строки и уборка пишутся под именем владельца ядра
(`db.KERNEL`): запись журнала — не «писал неизвестно кто» и тактов модулей не будит.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable, Final, Mapping

from awgbot.proto.errors import clip
from awgbot.proto.idem import Outcome

from .clock import STORE_TZ, Clock
from .db import KERNEL, Kernel

if TYPE_CHECKING:                       # диспетчер тянет транспорт — ядру нужен только тип вызова
    from awgbot.proto.dispatch import Call

log = logging.getLogger("awgbot.kernel")

ACTION_LOG_MAX: Final = 1_000_000       # строк; ≈ 180 МБ с двумя индексами
TRIM_SHARE: Final = 0.95                # до какой доли потолка вытесняются самые старые
PURGE_BATCH: Final = 500                # строк за один DELETE уборки
TARGET_MAX: Final = 64

# Пояс хранения — пояс часов ядра (`clock.STORE_TZ`), как у остальных моментов базы: у одного
# смещения моменты сравниваются строкой, и срок считается сравнением строк.

SYSTEM_PREFIX: Final = "system:"
LOGGED: Final = ("telegram:", "cli:")                  # чьи действия идут в журнал

# (операция, аргументы) → цель: «profile:12», «device:40»; пусто — цели нет
TargetOf = Callable[[str, Mapping[str, Any]], str]


def stamp(moment: datetime) -> str:
    """Момент строкой базы: до секунд, в поясе хранения."""
    return moment.astimezone(STORE_TZ).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Purged:
    """Итог уборки: сколько строк ушло по сроку, сколько вытеснено потолком и
    с какого момента журнал теперь начинается (пусто — журнал пуст)."""
    expired: int = 0
    trimmed: int = 0
    since: str = ""


class ActionLog:
    """Журнал действий в таблице `action_log`. `clock` — «сейчас» часов ядра (`Clock.now`): у журнала тот же
    «сейчас», что у модулей; не названы — настоящие."""

    def __init__(self, kernel: Kernel, *, target_of: TargetOf | None = None,
                 clock: Callable[[], datetime] = Clock().now) -> None:
        self._kernel: Final = kernel
        self._target_of: Final = target_of
        self._clock: Final = clock

    # ── запись ───────────────────────────────────────────────────────────────

    def on_act(self, call: Call, kwargs: Mapping[str, Any], outcome: Outcome) -> None:
        """Хук диспетчера: действие исполнено (успехом или отказом)."""
        actor = call.actor
        if actor is None or actor.startswith(SYSTEM_PREFIX):
            return
        self.write(actor, call.op, target=self._target(call.op, kwargs),
                   outcome="ok" if outcome.error is None else outcome.error[0], req=call.rid)

    def write(self, actor: str, op: str, *, target: str = "", outcome: str = "ok", req: str = "") -> None:
        """Строка журнала. Действие агента (`system:*`) не пишется и здесь —
        правило одно, каким бы путём строка ни пришла."""
        if not actor.startswith(LOGGED):
            return
        # журнал — местная служебная запись (рамка счётчиков): данные пользователей от неё не изменились
        with self._kernel.tx(owner=KERNEL, counters=True) as cur:
            cur.execute("INSERT INTO action_log (at, actor, op, target, outcome, req) VALUES (?, ?, ?, ?, ?, ?)",
                        (stamp(self._clock()), actor, op, target, outcome, req))

    def _target(self, op: str, kwargs: Mapping[str, Any]) -> str:
        if self._target_of is None:
            return ""
        try:
            return clip(self._target_of(op, kwargs), TARGET_MAX)
        except Exception:                                # noqa: BLE001 — строка без цели лучше, чем без строки
            log.exception("%s: цель действия для журнала не названа", op)
            return ""

    # ── уборка ───────────────────────────────────────────────────────────────

    def purge(self, days: int, *, batch: int = PURGE_BATCH) -> Purged:
        """Убрать строки старше `days` дней и, если журнал дошёл до потолка,
        вытеснить самые старые до `TRIM_SHARE` потолка. Пачками, каждая —
        своей транзакцией: замок записи не держится на всю уборку. О
        вытеснении потолком — строка журнала службы: сколько вытеснено и с
        какого момента журнал теперь начинается. Срок меньше дня не
        применяется: ошибка в настройке не должна стирать журнал."""
        size = max(1, int(batch))
        expired = 0
        if days >= 1:
            cutoff = stamp(self._clock() - timedelta(days=int(days)))
            expired = self._drain("SELECT id FROM action_log WHERE at < ? LIMIT ?", (cutoff,), None, size)
        else:
            log.warning("срок журнала действий %r дн. не применяется: нужен хотя бы день", days)
        trimmed = 0
        count = self._count()
        if count >= ACTION_LOG_MAX:
            trimmed = self._drain("SELECT id FROM action_log ORDER BY id LIMIT ?", (),
                                  count - int(ACTION_LOG_MAX * TRIM_SHARE), size)
        result = Purged(expired, trimmed, self._since())
        if expired or trimmed:
            log.info("журнал действий: убрано по сроку %d, вытеснено потолком %d", expired, trimmed)
        if trimmed:
            # человеку уборка не сообщается: о вытеснении потолком — только строка журнала службы
            log.info("журнал действий: потолок %d строк — вытеснено самых старых %d, журнал теперь с %s",
                     ACTION_LOG_MAX, trimmed, result.since or "—")
        return result

    def _drain(self, select: str, args: tuple[object, ...], want: int | None, size: int) -> int:
        """Удалять пачками строки запроса `select` (последняя подстановка —
        размер пачки), пока есть и пока не набралось `want`."""
        total = 0
        while want is None or total < want:
            step = size if want is None else min(size, want - total)
            with self._kernel.tx(owner=KERNEL, counters=True) as cur:
                removed = 0
                # сначала чтение: оператор записи открыл бы транзакцию и коммит, даже не найдя строк
                if cur.execute(select, (*args, 1)).fetchone() is not None:
                    cur.execute(f"DELETE FROM action_log WHERE id IN ({select})", (*args, step))
                    removed = int(cur.rowcount)
            total += removed
            if removed < step:
                break
        return total

    def _count(self) -> int:
        return int(self._kernel.conn().execute("SELECT COUNT(*) FROM action_log").fetchone()[0])

    def _since(self) -> str:
        row = self._kernel.conn().execute("SELECT at FROM action_log ORDER BY id LIMIT 1").fetchone()
        return str(row[0]) if row is not None else ""
