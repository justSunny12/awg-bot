"""api.py — договор модуля unit: юниты systemd из реестра core."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.unit.model import (UNIT_LINES, Adapter, AdapterPut, Settle, UnitEnvLine, UnitEnvPut, UnitName,
                                    UnitState)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd, Max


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

    # ── адаптер части бота: файл окружения её юнита и сам юнит ───────────────
    @act(time="script")
    def adapter_put(self, adapter: Adapter, secret: Fd) -> AdapterPut:
        """Включить адаптер или сменить его токен. Токен — содержимым дескриптора
        (обычный файл не длиннее `SECRET_MAX` байт; ASCII, пробельные по краям не в
        счёт; форма — номер бота из цифр, двоеточие, не меньше 20 знаков
        `[A-Za-z0-9_-]`): иное — `invalid{path: secret, why: shape}`, ничего не тронуто;
        сам токен в отказ и в журнал не идёт. Файл адаптера (`bot.env` каталога части
        бота, строка `BOT_TOKEN=…`, `0600`, владелец — пользователь части бота, не
        заведён — root) ложится закладкой: ссылка на пути — `failed{why: write, os}`.
        Прежний файл до итога отложен рядом (его содержимое не читается), второе
        включение до итога прежним считает тот же отложенный. Затем юнит включается
        и перезапускается по правилу `restart` (юнит, где живёт сам агент, — без
        ожидания). Отказ `systemctl` — `failed{why: enable | restart}`, отложенное
        вернулось на место; не уложился в срок — `timeout`, файлы как есть. Итог
        (принял ли адаптер токен) называет агент — `adapter_settle`."""

    @act(time="script")
    def adapter_settle(self, adapter: Adapter, accepted: bool) -> Settle:
        """Итог последнего включения: `accepted` — новый файл остаётся, отложенный
        прочь (`kept`); отказ — прежний файл на место и перезапуск (`restored`), а если
        прежнего не было — адаптер выключен, как `adapter_off` (`off`). Итога никто не
        ждёт (повтор того же итога) — `idle`, ничего не тронуто. Отложенное — не обычный
        файл — `failed{why: prev}`, ничего не тронуто; отказ перезапуска после возврата —
        его отказ (прежний файл уже на месте: перезапуск — `restart`)."""

    @act(time="script")
    def adapter_off(self, adapter: Adapter) -> bool:
        """Выключить адаптер: остановить юнит (юнит, где живёт сам агент, — без
        ожидания), выключить его, убрать файл адаптера и отложенное. Файла нет —
        то же самое, ответ `False`; был — `True`. Отказ `systemctl` — `failed{why:
        stop | disable}`, файлы как есть; остановка не уложилась в срок — `timeout`."""
