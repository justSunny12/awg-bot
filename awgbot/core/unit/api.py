"""api.py — договор модуля unit: юниты systemd из реестра core."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.unit.model import UNIT_LINES, UnitEnvLine, UnitEnvPut, UnitName, UnitState
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max


class Api(Protocol):
    @read
    def state(self, name: UnitName) -> UnitState:
        """`systemctl show` юнита: активен ли, включён ли, итог последнего прогона.
        Юнит не из реестра — `invalid`."""

    @act(time="script")
    def restart(self, name: UnitName) -> None:
        """Перезапустить юнит (у юнита обвязки шлюза это прогон скрипта с
        окружением юнита — до полутора минут). Служба агента (`awg-bot.service`) —
        без ожидания: приказ ставится в очередь systemd, ответ приходит до
        остановки агента, итог виден по состоянию юнита. Чужая служба из реестра (о ней
        core только отвечает) — `invalid`. Отказ — `failed` с хвостом
        вывода; не уложился в срок — `timeout` (юнит ещё работает: откатывать
        поверх нельзя)."""

    @read
    def env(self, name: UnitName) -> Annotated[tuple[UnitEnvLine, ...], Max(256)]:
        """Строки `Environment=KEY=…` юнита как записаны; файла нет — пусто."""

    @act
    def env_put(self, name: UnitName, lines: Annotated[tuple[UnitEnvLine, ...], Max(UNIT_LINES)]) -> UnitEnvPut:
        """Переписать строки `Environment=` юнита для названных ключей (ключа
        не было — строка встаёт перед первым `EnvironmentFile=`/`ExecStart=`,
        туда, где её ставит генератор; `present=False` — снять строку) и
        перечитать юниты. Значения — по форме ключа (ключи признания аплинка —
        base64, прочее — цифры, точки, косые, пробелы): иное — `invalid`. Не
        перечитались — прежний текст возвращён, `failed`. В ответе — прежние
        строки тех же ключей: откат — та же правка ими."""
