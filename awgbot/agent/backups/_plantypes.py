"""_plantypes.py — план восстановления как данные: случаи слота и линии базы, план слота и план целиком
(см. `plan`). Словарём (`to_dict`) план лежит рядом с отложенной копией и рядом с подготовленной — его
сверяет слияние после остановки службы (`signature`): что человек видел в вопросе, то и исполняется."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

SAME, CLEAN, UNREADABLE, FOREIGN = "same", "clean", "unreadable", "foreign"

# случаи слота при сопоставлении копии с установкой
C_SAME, C_REKEYED, C_DEVICE, C_TWIN = "same", "rekeyed", "device", "twin"
C_REMOVED, C_RESTORED, C_ADDED = "removed", "restored", "added"


def _known(kind: Any, d: Any) -> dict[str, Any]:
    """Только поля датакласса `kind`."""
    names = {f.name for f in fields(kind)}
    return {k: v for k, v in dict(d or {}).items() if k in names}


@dataclass
class SlotPlan:
    slot: int
    case: str
    name: str = ""
    label: str = ""
    link_if: str = ""


@dataclass
class Plan:
    line: str
    empty: bool = False                 # слотов нет и ни один не снимался: шлюзовая часть — из копии целиком
    slots: list[SlotPlan] = field(default_factory=list)
    replaced: tuple[int, int] = (0, 0)  # чужая копия: (профили, устройства), которые пропадут
    expired_now: int = 0                # другая линия: подписки, истёкшие к моменту восстановления
    host_copy: str = ""
    host_cur: str = ""
    first_slot_back: bool = False       # база не читается: слот 1 по файлам — мог быть снят
    created_at: str = ""
    version: str = ""                   # выпуск, на котором снята копия
    # ключи текущих линков (линк → ключ шлюзовой стороны, ключ стороны сервера), по которым план строился в
    # вопросе: слияние вне процесса агента строит план заново по ним — конфигов линков у него нет. В `signature`
    # не входят: смена ключей линка между вопросом и запуском на слияние не влияет («same» и «rekeyed» сливаются
    # одинаково)
    pubs: dict[str, tuple[str, str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["replaced"] = list(self.replaced)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Plan":
        """План из словаря; чужие поля отбрасываются, недостающие — по умолчанию."""
        got = _known(cls, d)
        got["slots"] = [SlotPlan(**_known(SlotPlan, s)) for s in got.get("slots") or [] if isinstance(s, dict)]
        got["replaced"] = tuple(got.get("replaced") or (0, 0))
        pubs = got.get("pubs")
        got["pubs"] = {str(k): (str(v[0]), str(v[1])) for k, v in pubs.items()
                       if isinstance(v, (list, tuple)) and len(v) == 2} if isinstance(pubs, dict) else {}
        return cls(**got)

    def signature(self) -> tuple[Any, ...]:
        """Что человек видел в вопросе: вид линии и случай каждого слота."""
        return (self.line, bool(self.empty), tuple(sorted((s.slot, s.case) for s in self.slots)))

    @property
    def same_line(self) -> bool:
        return self.line == SAME

    def current_slots(self) -> list[int]:
        """Слоты, которые остаются текущими (копия к ним применяется с их связностью)."""
        return [s.slot for s in self.slots if s.case in (C_SAME, C_REKEYED, C_DEVICE, C_TWIN, C_ADDED)]

    def offer_slots(self) -> list[int]:
        """Текущие слоты, которым предлагается копия их настроек из копии: добавленным после копии (и
        снятым и назначенным заново) — нечего."""
        return [s.slot for s in self.slots if s.case in (C_SAME, C_REKEYED, C_DEVICE, C_TWIN)]

    def removed_slots(self) -> list[int]:
        """Слоты копии, к которым она не применяется и которых нет сейчас."""
        live = set(self.current_slots())
        return [s.slot for s in self.slots if s.case == C_REMOVED and s.slot not in live]

    def copy_slots(self) -> list[int]:
        """Слоты, которые встают из копии целиком (пустой сервер)."""
        return [s.slot for s in self.slots if s.case == C_RESTORED]


__all__ = ["CLEAN", "C_ADDED", "C_DEVICE", "C_REKEYED", "C_REMOVED", "C_RESTORED", "C_SAME", "C_TWIN", "FOREIGN",
           "Plan", "SAME", "SlotPlan", "UNREADABLE"]
