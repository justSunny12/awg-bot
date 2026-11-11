"""bonus.py — бонус трафика при исчерпании: разбор ввода (N | N% | N% M | 0), расчёт от лимита профиля, подписи."""
from __future__ import annotations

import math
from dataclasses import dataclass

from awgbot.agent.traffic import _bonus
from awgbot.agent.traffic.model import Bonus
from awgbot.domain.services.types import BYTES_PER_GB

SETTING = "limits.traffic_bonus_gb"     # имя ключа — прежнее: «100» в conf читается как раньше
DEFAULT = _bonus.DEFAULT_GB
MAX_GB = _bonus.MAX_GB


@dataclass(frozen=True)
class BonusSpec:
    """Что выдавать при исчерпании. kind: off — бонуса нет; gb — ровно gb ГБ;
    pct — pct % лимита вверх до целых ГБ, не более половины лимита; pct_cap —
    pct % лимита вверх до целых ГБ, не более cap ГБ."""
    kind: str
    gb: int = 0
    pct: int = 0
    cap: int = 0

    def stored(self):
        """Значение для conf: число для «ГБ» и выкл., строка для процентов."""
        if self.kind == "off":
            return 0
        if self.kind == "gb":
            return self.gb
        if self.kind == "pct":
            return f"{self.pct}%"
        return f"{self.pct}% {self.cap}"


# Разбор и расчёт — у модуля трафика агента; здесь прежние имена и подписи экранов.

def _spec(b: Bonus) -> BonusSpec:
    return BonusSpec(b.kind, gb=b.gb, pct=b.pct, cap=b.cap)


def parse(raw) -> BonusSpec:
    """Ввод или значение conf → BonusSpec. «50» — 50 ГБ, «10%» — процент,
    «10% 50» — процент не более 50 ГБ, «0» — выкл. Иное — ValueError."""
    return _spec(_bonus.parse(raw))


def current(settings) -> BonusSpec:
    """Из conf; испорченное значение — умолчание (100 ГБ), как прежде."""
    return _spec(_bonus.current(settings.get(SETTING, DEFAULT)))


def bytes_for(spec: BonusSpec, limit_bytes: int) -> int:
    """Сколько байт выдать профилю с месячным лимитом limit_bytes. Лимита нет
    или бонус выключен — 0. Проценты — вверх до целых ГБ; «N%» — не более
    половины лимита, «N% M» — не более M ГБ."""
    return _bonus.bytes_for(Bonus(spec.kind, gb=spec.gb, pct=spec.pct, cap=spec.cap), limit_bytes)


def gb_text(num_bytes: int) -> str:
    """«10 ГБ», «0,5 ГБ», «0,25 ГБ» — до сотых, без хвостовых нулей."""
    gb = round(num_bytes / BYTES_PER_GB, 2)
    s = f"{gb:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",") + " ГБ"


def screen_text(spec: BonusSpec) -> str:
    """Строка экрана «💳 Подписки»: «выкл» / «50 ГБ» / «10% лимита» / «10% лимита, не более 50 ГБ»."""
    if spec.kind == "off":
        return "выкл"
    if spec.kind == "gb":
        return f"{spec.gb} ГБ"
    if spec.kind == "pct":
        return f"{spec.pct}% лимита"
    return f"{spec.pct}% лимита, не более {spec.cap} ГБ"


def button_text(spec: BonusSpec) -> str:
    """Подпись кнопки: «выкл» / «50 ГБ» / «10%» / «10%, ≤ 50 ГБ»."""
    if spec.kind == "off":
        return "выкл"
    if spec.kind == "gb":
        return f"{spec.gb} ГБ"
    if spec.kind == "pct":
        return f"{spec.pct}%"
    return f"{spec.pct}%, ≤ {spec.cap} ГБ"


def admin_note(spec: BonusSpec, given: int, limit_bytes: int) -> str:
    """Скобка в уведомлении админу: у процентов — откуда число («10% лимита»);
    упёрлись в потолок — и он: у «N%» — «10% лимита, не более половины», у
    «N% M» — «10% лимита, не более 50 ГБ»; у «ГБ» — пусто."""
    if spec.kind == "pct":
        # упёрлись в половину лимита (маленький лимит, округление вверх) — так и сказать
        halved = given >= limit_bytes // 2 and math.ceil(limit_bytes * spec.pct / 100 / BYTES_PER_GB) * BYTES_PER_GB > given
        return f"{spec.pct}% лимита, не более половины" if halved else f"{spec.pct}% лимита"
    if spec.kind == "pct_cap":
        capped = given >= spec.cap * BYTES_PER_GB and limit_bytes * spec.pct / 100 > given
        return f"{spec.pct}% лимита, не более {spec.cap} ГБ" if capped else f"{spec.pct}% лимита"
    return ""
