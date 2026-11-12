"""
legacy42.py — копии (см. __init__): база копии выпусков 4.x — шагом схемы.

Копия 4.x (метка 2, база шагов схемы не проходила, версия не ниже
`BACKUP_FLOOR`) восстанавливается как копия своей версии, но сначала её база
проходит тот же шаг схемы, что база установки при обновлении на эту версию: то
же ядро над файлом и те же шаги (`migrate.run`) с теми же операторами свежей
схемы. Администратор шага — из окружения самой копии: при обновлении шаг берёт
его из окружения установки, а копия несёт своё. Поэтому переведённая база —
та, что дало бы обновление той установки в момент копии; дальше план и слияние
идут по ней, как у копии своей схемы. Перехода на выпуск копии нет: на 4.x
вниз не идут.

Перевод — на месте, в распакованной копии во временном каталоге (до остановки
службы в терминале, во временном файле при осмотре из чата): живое не
трогается. Провал шага (ключ состояния без владельца в реестре и любой другой) —
отказ с кодом причины ядра (`MigrateError.why`), его словами и, у ключей, их
именами; транзакция шага откачена, база копии осталась в прежней схеме.

Вместе с базой переводятся настройки копии: app.yaml выпуска 4.2.x несёт копию
раздела `reserve`, оставленную переносом 4.2.0 (с меткой переноса), — она
снимается тем же правилом, что вторая половина обновления снимает её в живом
app.yaml (`common.movedconf`). Слияние берёт app.yaml копии за основу и лишних
разделов не снимает, а шаг обновления, который убрал бы раздел, после
восстановления уже не придёт. Раздел без метки переноса не трогается.

Операторы свежей схемы и номер администратора отдаёт вызывающий: схема — у
прежнего слоя базы, окружение копии читает метка копии. Ключ и фраза копий сюда
не приходят: шаг видит базу и настройки.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Mapping, Sequence

from awgbot.agent.backups import _accept
from awgbot.agent.backups import model as m
from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.db import BUSY_TIMEOUT_MS, Kernel
from awgbot.agent.kernel.errors import MigrateError, StepUnownedError
from awgbot.common import compat, movedconf

BASE: Final = os.path.join("state", "bot.db")          # база в распакованной копии
APP: Final = os.path.join("state", "conf", "app.yaml")  # настройки в распакованной копии
BUSY_MS: Final = BUSY_TIMEOUT_MS                       # ожидание замка записи — как у ядра


@dataclass(frozen=True)
class CopyFacts:
    """Итог перевода базы копии. `before`/`after` — номер схемы до и после,
    `steps` — пройденные шаги (пусто — база уже была на шагах, переводить
    нечего), `admin` — с каким администратором шёл шаг (0 — не назван);
    отказ — `why` (код причины ядра или `model.DB_UNREADABLE`), `detail` —
    причина ядра словами, `keys` — ключи состояния без владельца."""
    before: int = 0
    after: int = 0
    steps: tuple[int, ...] = ()
    admin: int = 0
    why: str = ""
    detail: str = ""
    keys: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.why


def former(label: Mapping[str, Any] | None) -> bool:
    """Копия выпуска 4.x: метка 2 с версией ниже линии совместимости. Правило
    приёма такую копию пропускает только через шаг схемы — её база
    восстанавливается переведённой, перехода на выпуск копии нет."""
    if not label:
        return False
    return label.get("schema") == _accept.SCHEMA_42 and compat.below_floor(str(label.get("version") or ""))


def needs_step(raw: bytes | None) -> bool:
    """База копии (байтами или её заголовком) шагов схемы не проходила."""
    got = _accept.head(raw)
    return got is not None and got[0] == 0


def admin_number(text: str) -> int:
    """Номер администратора из окружения копии; не число — 0 (шаг идёт без
    администратора, как обновление установки без него)."""
    text = str(text or "").strip()
    return int(text) if text.isdigit() else 0


def _head(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read(100)
    except OSError:
        return None


def drop_moved_conf(copy_dir: str) -> None:
    """Копия раздела `reserve` с меткой переноса — прочь из app.yaml распакованной
    копии. Файл, который не разбирается, остаётся как есть: его разбирает слияние,
    и отказ скажет оно."""
    try:
        movedconf.drop_reserve_copy(Path(copy_dir) / APP, marked_only=True)
    except Exception:                                  # noqa: BLE001 — разбор ruamel: класс ошибки модулю не виден
        pass


def migrate_copy(copy_dir: str, *, admin_id: int, schema: Sequence[str]) -> CopyFacts:
    """Перевести базу распакованной копии `copy_dir` шагом схемы на месте и снять
    из её app.yaml след перенесённого раздела. База уже на шагах — базу не
    трогает (её номер в итоге); не база или база без таблиц — `DB_UNREADABLE`;
    провал шага — отказ с причиной ядра (настройки тоже не тронуты). Ошибка
    чтения самого файла базы (повреждён, занят) — исключением как есть."""
    path = os.path.join(copy_dir, BASE)
    head = _accept.head(_head(path))
    if head is None:
        return CopyFacts(why=m.DB_UNREADABLE)
    if head[0] != 0:
        # уже на шагах (переведена раньше или своей схемы): заголовок не трогается
        drop_moved_conf(copy_dir)
        return CopyFacts(before=head[0], after=head[0], admin=admin_id)
    kernel = Kernel(path, busy_timeout_ms=BUSY_MS)
    try:
        if migrate.shape(kernel.conn()) != "live":
            # пустую базу шаги «досоздали» бы номером схемы без данных — это не копия
            return CopyFacts(why=m.DB_UNREADABLE)
        try:
            report = migrate.run(kernel, admin_id=admin_id, schema=tuple(schema))
        except MigrateError as e:
            keys = e.keys if isinstance(e, StepUnownedError) else ()
            return CopyFacts(before=0, after=0, admin=admin_id, why=e.why, detail=str(e), keys=tuple(keys))
        # база — одним файлом, как её кладёт копия: план, слияние и раскладка читают только bot.db
        kernel.conn().execute("PRAGMA journal_mode = DELETE")
        drop_moved_conf(copy_dir)
        return CopyFacts(before=report.before, after=report.after, admin=admin_id,
                         steps=tuple(s.number for s in report.steps))
    finally:
        kernel.close()
