"""
classes.py — часть пакета rsvjrn (см. __init__): реестр классов данных базы.

У каждой таблицы и колонки — ровно один класс; новая таблица или колонка
без класса роняет тест-сторож. Класс отвечает на вопрос «чьё это и пишет ли
это следующий»:

  решение   пишет только держатель эпохи (профили, устройства, сроки, паузы,
            квоты, приглашения, ключи состояния из белого списка реплики)
  маска     решение, побитное (block_reason профиля и устройства)
  секрет    решение, которое от основы к резерву не едет (закрытый ключ)
  счётчик   измерение: пишет каждая сторона (трафик, рукопожатие)
  история   журнал изменений: дописка вместе с решением, чистка по сроку — своя
  хост      данные хоста основы (слоты шлюзов)
  местное   только этого хоста (сэмплы опроса, пара, меню, служебное)

Запрет у следующего стоит на решениях, масках и секретах; история
пишется только в одной транзакции с решением (отказ решения откатывает и
её), чистка по сроку следующему разрешена.
"""
from __future__ import annotations

from typing import Any

from awgbot.proto import owners

# Сосед прежнего слоя: имя ставит сборка прежнего пути (awgbot/util/rsvjrn) при импорте —
# модуль его не импортирует.
HOST_TRIMMED: Any = None                            # awgbot.util.dbnames.HOST_TRIMMED

DECISION = "решение"
MASK = "маска"
SECRET = "секрет"
COUNTER = "счётчик"
HISTORY = "история"
HOST = "хост"
LOCAL = "местное"

DENIED = (DECISION, MASK, SECRET)

# таблица → класс всех колонок; у смешанных — {колонка: класс}. Записан в реестре владения
# (поле jrn таблицы): класс стоит рядом с владельцем, а не отдельным перечнем
TABLES: dict[str, str | dict[str, str]] = {
    rec.name: dict(rec.data["jrn"]) if isinstance(rec.data["jrn"], dict) else str(rec.data["jrn"])
    for rec in owners.load().of_kind("db") if "jrn" in rec.data
}
# таблицы состояния владельцев: класс таблицы — у ключей, не названных решением; ключи-решения
# сторожат свои триггеры (STATE_DECISION), а не колонки
TABLES.update({rec.name: LOCAL for rec in owners.load().of_kind("state")})

# ключи состояния — решения: поле jrn ключа в реестре. Из белого списка реплики решениями
# не названы выбор слота шлюзов (его меняет живость шлюзов самого хоста, routing/liveness) и
# итог проверки ящика (email_check пишет запасной канал критичных алертов и предстартовая
# проверка — на каждом хосте свои): у следующего они остаются своими
STATE_DECISION: tuple[str, ...] = owners.load().state_forms(jrn=DECISION)


def _of_class(kind: str) -> dict[str, tuple[str, ...]]:
    """Таблица → колонки класса kind (только смешанные таблицы, где он назван)."""
    return {t: tuple(c for c, k in spec.items() if k == kind) for t, spec in TABLES.items()
            if isinstance(spec, dict) and kind in spec.values()}


MASK_COLUMNS: dict[str, tuple[str, ...]] = _of_class(MASK)       # маски — побитно при перебазировании
# секреты основы (закрытый ключ устройства): у бота на резерве их нет — пусто в событии значит
# «не трогать», а не «стереть»
SECRET_COLUMNS: dict[str, tuple[str, ...]] = _of_class(SECRET)


def class_of(table: str, column: str) -> str | None:
    """Класс колонки; None — таблицы или колонки в реестре нет."""
    spec = TABLES.get(table)
    if spec is None:
        return None
    if isinstance(spec, str):
        return spec
    return spec.get(column) or spec.get("*")


def denied_columns(table: str, columns: list[str]) -> list[str]:
    """Колонки таблицы, запись которых следующему запрещена (по порядку схемы)."""
    return [c for c in columns if class_of(table, c) in DENIED]


# в хвост старой эпохи не идут (rebase, apply.undo): данные хоста (их держатель не захватывает — не
# вернутся) и архивы месяца (их пишет сброс месяца, а сброс хвоста пропускается)
NOT_TAIL = ("gateways", "traffic_monthly", "server_traffic_monthly")


def captured_columns(table: str, columns: list[str], guest: bool = False) -> list[str]:
    """Колонки, которые держатель пишет событием: решения и маски; секреты — только
    у гостя (от основы к резерву закрытые ключи не едут); данные
    хоста основы — только у основы (гостю они нужны, основе от гостя — нет), без обрезанных
    (dbnames.HOST_TRIMMED — те же, что режет реплика)."""
    want = (DECISION, MASK, SECRET) if guest else (DECISION, MASK, HOST)
    trimmed = HOST_TRIMMED.get(table, {})
    return [c for c in columns if class_of(table, c) in want and c not in trimmed]


def history_captured(table: str, guest: bool = False) -> bool:
    """История едет только от гостя к основе (дописками)."""
    return bool(guest) and TABLES.get(table) == HISTORY


def unclassified(schema: dict[str, list[str]]) -> list[str]:
    """«таблица» или «таблица.колонка» без класса — для сторожа."""
    out: list[str] = []
    for table, cols in schema.items():
        if table.startswith("sqlite_"):
            continue
        if table not in TABLES:
            out.append(table)
            continue
        spec = TABLES[table]
        if isinstance(spec, dict) and "*" not in spec:
            out += [f"{table}.{c}" for c in cols if c not in spec]
    return out
