"""keep.py — копия настроек шлюза на сервере (domain/gwkeep): хранение блока
gwkeep_<слот>, ответ на hello — что вернуть шлюзу и вернуть ли вообще,
приём `keep`, строка карточки.

Тело — у модуля канала агента (`agent/slots/keep/_keep.py`); здесь прежние
имена методов.
"""
from __future__ import annotations

from .common import chan


class KeepMixin:
    def gwkeep(self, slot_id: int) -> dict:
        return chan(self).keep(slot_id)

    def _gwkeep_save(self, slot_id: int, block: dict) -> None:
        chan(self).keep_save(slot_id, block)

    def _slot_same_device(self, slot_id: int, dev_pub: str) -> bool:
        """Блок — от устройства этого слота (или его двойника в окне переезда)."""
        return chan(self).keep_same_device(slot_id, dev_pub)

    def gwkeep_device_moved(self, slot_id: int, old_pub: str, new_pub: str) -> None:
        """Финал переезда: блок помечается новым ключом той же машины."""
        chan(self).keep_device_moved(slot_id, old_pub, new_pub)

    def gwkeep_hello(self, slot_id: int, keep_hash: str, keep_new: bool, keep_fresh: bool) -> tuple[str, dict]:
        """Ответ на hello агента с keep1: (вид, тело) — keep_back, keep_none или keep_ok."""
        return chan(self).keep_hello(slot_id, keep_hash, keep_new, keep_fresh)

    def gwkeep_in(self, slot_id: int, body: dict) -> str:
        """Блок от агента: сохранить, снять предложение. Возвращает отпечаток сохранённого."""
        return chan(self).keep_in(slot_id, body)

    def gwkeep_card(self, slot_id: int, agent_caps=None, online: bool = False) -> dict:
        """Строка карточки: {"state": saved|asked|outdated|"", "at", "asked"}."""
        return chan(self).keep_card(slot_id, agent_caps, online)
