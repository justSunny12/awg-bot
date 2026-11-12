"""reserve_pult.py — часть пакета notices (см. __init__): уведомления «пульт у
основы» (domain/services/reserve/pult).

Тексты — у текстов резерва (`render/reserve/pult.py`); здесь прежние имена —
те же объекты."""
from __future__ import annotations

from awgbot.render.reserve.pult import plural_ru, pult_at_primary, pult_handed, pult_taken  # noqa: F401  — те же объекты

from .reserve_fmt import _n  # noqa: F401  — прежнее имя модуля
