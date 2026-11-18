"""api.py — договор модуля unit: юниты systemd из закрытого перечня и адаптер части бота.

Состояние юнитов из перечня, перезапуск юнитов частей, файл и юнит адаптера части бота.
Строки юнита обвязки шлюза и её перезапуск — `link.gw_env*`, `link.gw_reassert`; юниты
гостя — `zone`; sshd — `host`.

Классы: все операции — `agent`; `state` и `iface_state` — ещё и `cli` (терминал при
остановленном агенте: «служба не поднялась — что делать»).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.unit.model import Adapter, AdapterPut, Restartable, Settle, UnitName, UnitState
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd, IfName


class Api(Protocol):
    @read
    def state(self, name: UnitName) -> UnitState:
        """Юнит со слов systemd: активен ли, включён ли, итог последнего прогона. systemd
        не ответил — поля пусты."""

    @read
    def iface_state(self, iface: IfName) -> UnitState:
        """Юнит подъёма интерфейса AWG (`awg-quick@<iface>`) со слов systemd — только
        состояние: включён ли он на автозагрузку и активен ли."""

    @act(time="script")
    def restart(self, name: Restartable) -> None:
        """Перезапустить юнит части. Юнит, где живёт сам вызывающий, — без ожидания: приказ
        ставится в очередь systemd, ответ приходит до остановки, итог виден по состоянию
        юнита. Отказ — `failed{why: restart}` с текстом системы; не уложился в срок —
        `timeout` (юнит ещё работает: откатывать поверх нельзя)."""

    # ── адаптер части бота: файл окружения её юнита и сам юнит ───────────────
    @act(time="script")
    def adapter_put(self, adapter: Adapter, secret: Fd) -> AdapterPut:
        """Включить адаптер или сменить его токен. Токен — содержимым дескриптора
        (обычный файл не длиннее `SECRET_MAX` байт; ASCII, пробельные по краям не в
        счёт; форма — номер бота из цифр, двоеточие, не меньше 20 знаков
        `[A-Za-z0-9_-]`): иное — `invalid{path: secret, why: shape}`, ничего не тронуто;
        сам токен в отказ и в журнал не идёт. Файл адаптера (каталог части бота, строка
        токена, `0600`, владелец — пользователь части бота, не заведён — root) ложится
        закладкой: ссылка на пути — `failed{why: write}`. Прежний файл до итога отложен
        рядом (его содержимое не читается), второе включение до итога прежним считает тот
        же отложенный. Затем юнит включается и перезапускается по правилу `restart`.
        Отказ `systemctl` — `failed{why: enable | restart}`, отложенное вернулось на место;
        не уложился в срок — `timeout`, файлы как есть. Итог (принял ли адаптер токен)
        называет агент — `adapter_settle`."""

    @act(time="script")
    def adapter_settle(self, adapter: Adapter, accepted: bool) -> Settle:
        """Итог последнего включения: `accepted` — новый файл остаётся, отложенный прочь
        (`kept`); отказ — прежний файл на место и перезапуск (`restored`), а если прежнего
        не было — адаптер выключен, как `adapter_off` (`off`). Итога никто не ждёт (повтор
        того же итога) — `idle`, ничего не тронуто. Отложенное — не обычный файл —
        `failed{why: prev}`, ничего не тронуто; отказ перезапуска после возврата — его
        отказ (прежний файл уже на месте)."""

    @act(time="script")
    def adapter_off(self, adapter: Adapter) -> bool:
        """Выключить адаптер: остановить юнит части бота, выключить его, убрать файл
        адаптера и отложенное. Файла нет — то же самое, ответ `False`; был — `True`. Отказ
        `systemctl` — `failed{why: stop | disable}`, файлы как есть; остановка не уложилась
        в срок — `timeout`."""
