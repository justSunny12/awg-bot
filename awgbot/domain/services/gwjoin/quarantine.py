"""quarantine.py — часть пакета gwjoin (см. __init__): признак сопряжения для
остального бота.

Тело — у модуля сопряжения агента (`agent/slots/join/_quarantine.py`); здесь
прежние имена методов и чтение штампа «сопряжение» в конфиге линка (у службы
хоста) для порта модуля.
"""
from __future__ import annotations


class GwJoinQuarantineMixin:
    """Кто сейчас в сопряжении."""

    def gwjoin_active(self) -> bool:
        """Идёт сопряжение — переход линков на I1 и прочие автоматические смены ключей ждут."""
        return self.agent.join.active()

    def gwjoin_slot_busy(self, slot_id: int) -> bool:
        """Слот в сопряжении (команда жива, код принят, возврат ещё идёт)."""
        return self.agent.join.slot_busy(slot_id)

    def gwjoin_busy_slot(self):
        """(слот, имя) первого живого сопряжения; нет — None."""
        return self.agent.join.busy_slot()

    def gwjoin_replacing(self, slot_id: int) -> bool:
        """Слот в замене устройства до фиксации смены ключей после кода."""
        return self.agent.join.replacing(slot_id)

    def gwjoin_session_barred(self, slot_id: int) -> bool:
        """Обычная сессия слота (hello без join) не открывается, пока слот в сопряжении."""
        return self.agent.join.session_barred(slot_id)

    @staticmethod
    def _gwjoin_stamped(link_if: str) -> bool:
        """Штамп сопряжения в первых строках конфига линка (у службы хоста, без
        ключей); конфига нет — штампа нет. Не прочитан или служба хоста не
        ответила — исключение (`OSError`, `HostFilesRefused`), а не «штампа нет»:
        по нему закрыта обычная сессия слота на ключах токена."""
        from awgbot.core.iface.model import JOIN_STAMP, JOIN_STAMP_LINES
        from awgbot.infra import hostfiles
        try:
            text = hostfiles.open_text(link_if)
        except FileNotFoundError:
            return False
        return any(line.startswith(JOIN_STAMP) for line in text.splitlines()[:JOIN_STAMP_LINES])

    def gwjoin_new_cards(self) -> list[dict]:
        """Новые слоты в сопряжении — для экрана «🛰 Шлюзы»: [{"slot", "name", "state", "until"}]."""
        return self.agent.join.new_cards()

    def gwjoin_card(self, slot_id: int) -> dict:
        """Для карточки и списка шлюзов: {"state": waiting | code | replace, "until": ISO} или пусто."""
        return self.agent.join.card(slot_id)
