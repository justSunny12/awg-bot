"""_return.py — слияние возврата пользователей с резерва операцией модуля.

Тело — трёхстороннее слияние `merge/reserve.py::merge`; операцию зовёт резерв
на шаге слияния возврата: реплика ложится в живую базу на месте, отметка — той же
транзакцией. Общие для пары имена строк телу отдаёт сборка модуля (`Ports.rows`).
Здесь — только перевод: отметка договора — в пару (ключ, значение)
тела, итог тела — в `MergeReport`, отказ тела с причиной договора — в
`failed{why}`; отказ без причины договора и ошибки базы уходят как есть.
"""
from __future__ import annotations

from typing import Any, Mapping

from awgbot.agent.backups.merge import reserve as _body
from awgbot.agent.backups.merge._ports import PairRows
from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED, LostRow, MergeMark, MergeReport
from awgbot.proto.errors import ApiError


def _counts(per: Mapping[str, Any]) -> dict[str, int]:
    return {str(table): int(n) for table, n in per.items()}


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _lost(row: Mapping[str, Any]) -> LostRow:
    """Строка отчёта тела: у сироты — `kind` и имя профиля, у уступившей — колонка,
    значение и имя профиля, если тело его знает (у устройства)."""
    if row.get("kind") == "orphan":
        return LostRow(kind="orphan", table=str(row["table"]), id=int(row["id"]), name=_text(row.get("name")),
                       owner=_text(row.get("owner")))
    return LostRow(kind="conflict", table=str(row["table"]), id=int(row["id"]), name=_text(row.get("name")),
                   column=_text(row.get("column")), value=_text(row.get("value")), owner=_text(row.get("owner")))


def merge_return(rows: PairRows, cur: str, base: str, rep: str, no_delete: bool,
                 mark: MergeMark | None) -> MergeReport:
    try:
        rpt = _body.merge(rows, cur, base, rep, no_delete=no_delete,
                          mark=(mark.key, mark.value) if mark is not None else None)
    except _body.MergeError as e:
        if e.why == PEER_FORMER:
            raise ApiError("failed", {"why": PEER_FORMER}) from e
        if e.why == UNRULED:
            raise ApiError("failed", {"why": UNRULED, "table": str(e.data.get("table") or "")}) from e
        if e.why == ORPHANS:
            raise ApiError("failed", {"why": ORPHANS, "tables": [str(t) for t in e.data.get("tables") or ()]}) from e
        raise
    return MergeReport(inserted=_counts(rpt.inserted), deleted=_counts(rpt.deleted), updated=_counts(rpt.updated),
                       remapped=_counts(rpt.remapped), appended=_counts(rpt.appended),
                       lost=[_lost(x) for x in rpt.lost], month_archived=int(rpt.month_archived))
