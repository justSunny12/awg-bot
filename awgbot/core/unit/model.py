"""model.py — типы договора модуля unit: юниты systemd из закрытого перечня и адаптер части бота."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

SECRET_MAX: Final = 256                  # байт токена адаптера в дескрипторе (у Telegram — около 46)
# Юниты, о которых служба хоста отвечает (`state`); юнит подъёма интерфейса AWG
# (`awg-quick@<интерфейс>`) — `iface_state`. Юниты частей — служба хоста, агент и бот: включены ли они на
# автозагрузку, кроме systemd сказать некому (установщик, который их включает, во время работы не запущен).
UnitName = Literal["awg-core.service", "awg-agent.service", "awg-bot.service", "awg-link-gw.service",
                   "awg-bot-routing.service",
                   "awgbot-admin-dns.service", "nftables.service",
                   "avahi-daemon.service", "firewalld.service"]
# юниты частей: только их перезапускают по слову агента (`restart`)
Restartable = Literal["awg-agent.service", "awg-bot.service"]
ActiveState = Literal["", "active", "reloading", "inactive", "failed", "activating", "deactivating", "maintenance"]
FileState = Literal["", "enabled", "enabled-runtime", "linked", "linked-runtime", "alias", "masked",
                    "masked-runtime", "static", "indirect", "disabled", "generated", "transient", "bad", "not-found"]
UnitResult = Literal["", "success", "protocol", "timeout", "exit-code", "signal", "core-dump", "watchdog",
                     "start-limit-hit", "resources", "oom-kill"]   # итог последнего прогона юнита
# слова `UnitFileState`, при которых юнит поднимается при загрузке, как код 0 у `systemctl is-enabled`:
# включён, в том числе статически, через другой юнит или ссылкой
ENABLED: Final[frozenset[FileState]] = frozenset({"enabled", "enabled-runtime", "static", "indirect", "generated",
                                                  "transient", "alias"})
Adapter = Literal["telegram"]            # адаптер части бота: сегодня один — Telegram
# итог включения адаптера: `kept` — новый файл принят, прежний убран; `restored` — прежний файл
# вернулся, юнит перезапущен; `off` — прежнего не было: адаптер выключен; `idle` — итога никто не
# ждал (повтор того же итога или итог без включения): ничего не тронуто
Settle = Literal["kept", "restored", "off", "idle"]


@dataclass(frozen=True)
class UnitState:
    """Состояние юнита со слов systemd: `ActiveState`, `UnitFileState`, `Result`; systemd не
    ответил — поля пусты, `job` ложно.

    `job` — за юнитом стоит задание systemd (запуск, остановка, перезапуск: ждёт очереди или
    исполняется). Юнит, чей запуск ждёт другого юнита по порядку, остаётся `inactive` — без
    этого поля его не отличить от остановленного."""
    active: ActiveState
    file_state: FileState
    result: UnitResult
    job: bool = False


@dataclass(frozen=True)
class AdapterPut:
    """Итог записи файла адаптера: `prev` — прежний файл отложен до итога и вернётся по
    отказу (`adapter_settle(…, accepted=False)`); `False` — прежнего не было, и отказ
    выключит адаптер."""
    prev: bool


__all__ = ["ENABLED", "SECRET_MAX", "UnitName", "Restartable", "ActiveState", "FileState", "UnitResult", "Adapter",
           "Settle", "UnitState", "AdapterPut"]
