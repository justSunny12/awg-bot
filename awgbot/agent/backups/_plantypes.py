"""_plantypes.py — план восстановления как данные: случаи слота и линии базы,
план слота и план целиком (см. `plan`)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SAME, CLEAN, UNREADABLE, FOREIGN = "same", "clean", "unreadable", "foreign"

# случаи слота при сопоставлении бэкапа с установкой
C_SAME, C_REKEYED, C_DEVICE, C_TWIN = "same", "rekeyed", "device", "twin"
C_REMOVED, C_RESTORED, C_ADDED = "removed", "restored", "added"

REMOVED_KEY = "gw_removed"             # журнал снятых слотов (gateway_link/mark.py)


def _known(kind: Any, d: Any) -> dict[str, Any]:
    """Только поля датакласса kind (from_dict терпим к версиям)."""
    from dataclasses import fields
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
    empty: bool = False                # слотов нет и ни один не снимался: шлюзовая часть — из копии целиком
    slots: list[SlotPlan] = field(default_factory=list)
    replaced: tuple[int, int] = (0, 0)  # чужая копия: (профили, устройства), которые пропадут
    expired_now: int = 0                # другая линия: подписки, истёкшие к моменту восстановления
    host_copy: str = ""
    host_cur: str = ""
    first_slot_back: bool = False      # база не читается: слот 1 по файлам — мог быть снят
    created_at: str = ""
    release: dict[str, Any] = field(default_factory=dict)   # переход на выпуск бэкапа (fleet/restore.public)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["replaced"] = list(self.replaced)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Plan":
        """План из словаря — терпимо к полям других версий: вторую половину
        перехода на выпуск исполняет код другой версии, и план, записанный
        новой, несёт поля, которых старая не знает (и наоборот). Чужие поля
        отбрасываются, недостающие — по умолчанию."""
        d = _known(cls, d)
        d["slots"] = [SlotPlan(**_known(SlotPlan, s)) for s in d.get("slots") or [] if isinstance(s, dict)]
        d["replaced"] = tuple(d.get("replaced") or (0, 0))
        return cls(**d)

    def signature(self) -> tuple[Any, ...]:
        """Что человек видел в вопросе: вид линии и случай каждого слота."""
        return (self.line, bool(self.empty), tuple(sorted((s.slot, s.case) for s in self.slots)))

    def slot(self, n: int) -> SlotPlan | None:
        return next((s for s in self.slots if s.slot == n), None)

    @property
    def same_line(self) -> bool:
        return self.line == SAME

    def current_slots(self) -> list[int]:
        """Слоты, которые остаются текущими (копия к ним применяется с их
        связностью)."""
        return [s.slot for s in self.slots if s.case in (C_SAME, C_REKEYED, C_DEVICE, C_TWIN, C_ADDED)]

    def offer_slots(self) -> list[int]:
        """Текущие слоты, которым предлагается копия их настроек из бэкапа:
        добавленным после бэкапа (и снятым и назначенным заново) — нечего."""
        return [s.slot for s in self.slots if s.case in (C_SAME, C_REKEYED, C_DEVICE, C_TWIN)]

    def removed_slots(self) -> list[int]:
        """Слоты бэкапа, к которым он не применяется, и которых нет сейчас."""
        live = set(self.current_slots())
        return [s.slot for s in self.slots if s.case == C_REMOVED and s.slot not in live]

    def copy_slots(self) -> list[int]:
        """Слоты, которые встают из копии целиком (пустой сервер)."""
        return [s.slot for s in self.slots if s.case == C_RESTORED]
