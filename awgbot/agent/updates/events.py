"""events.py — что выпускает модуль updates: своя установка (найден выпуск, итог обновления, откат сторожем, обрыв
установки, уборка снимка данных) и набор (слово хода, догон и следование шлюзов); у шлюза — «обновился по команде
сервера».

Действия «после доставки»: `updates.rolled_told` — о метке отката сторожем сказано (или адресату не доставить —
повторять некому): та же метка снимается; `updates.result_shown` — итог обновления показан: отметок сообщений у
агента нет (их держит бот), делать модулю по доставке нечего. «Один раз» — `updates.notified` (отметка — ключ
`update_notified_tag`, её ставит такт проверки в той же транзакции, что выпуск).
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.kernel.events import Ack, Row
from awgbot.proto.events import (evt_gateway_catchup_failed, evt_gateway_caught_up, evt_gateway_followed,
                                 evt_gateway_updated, evt_softwareUpdate_applied, evt_softwareUpdate_available,
                                 evt_softwareUpdate_fleet_progress, evt_softwareUpdate_install_aborted,
                                 evt_softwareUpdate_not_applied, evt_softwareUpdate_prev_data_dropped,
                                 evt_softwareUpdate_rolled_back)

EMITS: Final = (evt_gateway_catchup_failed, evt_gateway_caught_up, evt_gateway_followed, evt_gateway_updated,
                evt_softwareUpdate_applied, evt_softwareUpdate_available, evt_softwareUpdate_fleet_progress,
                evt_softwareUpdate_install_aborted, evt_softwareUpdate_not_applied,
                evt_softwareUpdate_prev_data_dropped, evt_softwareUpdate_rolled_back)
ROLLED_TOLD: Final = "updates.rolled_told"
RESULT_SHOWN: Final = "updates.result_shown"
ACKS: Final = frozenset({ROLLED_TOLD, RESULT_SHOWN})
ONCE: Final = frozenset({"updates.notified"})


def acks(rolled_told: Callable[[str], None]) -> Mapping[str, Ack]:
    def rolled(row: Row) -> None:
        mark = row.fields.get("mark")
        if isinstance(mark, str) and mark:
            rolled_told(mark)

    def shown(row: Row) -> None:
        return None

    return {ROLLED_TOLD: Ack(rolled), RESULT_SHOWN: Ack(shown)}


__all__ = ["ACKS", "EMITS", "ONCE", "RESULT_SHOWN", "ROLLED_TOLD", "acks"]
