"""model.py — типы договора gw.join: подключение шлюза командой (установщик шлюза `--join` через `tools/join.py`) и
отметки установки.

Сопряжение — только между сторонами одной линии выпусков: сервер другой линии отвечает отказом «нужен выпуск X»
(`why = version`, `need`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Hidden, Max, Min, Moment, SysText

# `keyed` — постоянные ключи линка закреплены (факт фиксации записан в той же транзакции, что снятие перехода
# `gw.rekey`), полной обвязки ещё нет
Phase = Literal["pairing", "accepted", "keyed", "linked", "refused", "done"]
Code = Annotated[str, Max(16)]                   # код подтверждения для экрана терминала
# почему сопряжение не идёт: токен просрочен / сервер отказал (`refused_why` — его код `kinds.JOIN_WHY`) / другая
# линия выпусков (`need` — какой выпуск нужен) / линк на ключах токена не поднялся / полная обвязка не встала
JoinWhy = Literal["", "expired", "refused", "version", "link", "plumbing"]
Token = Annotated[str, Min(16), Max(2048), Hidden()]       # команда подключения целиком — секрет


@dataclass(frozen=True)
class Progress:
    """Ход сопряжения для терминала: фаза, код (пока ждём ввода в боте сервера), осталось попыток, срок токена,
    номер сопряжения (тот же, что в токене: повтор той же команды отличим от другой — не секрет, секрет — закрытый
    ключ токена), причина кодом и её данные (`refused_why` — код сервера, `need` — нужный выпуск), текст системы."""
    phase: Phase
    code: Code
    tries_left: Annotated[int, Min(0)] | None
    until: Moment | None
    id: Annotated[str, Max(16)]
    why: JoinWhy = ""
    refused_why: Annotated[str, Max(16)] = ""
    need: Annotated[str, Max(24)] = ""
    detail: SysText = ""


# отказы `begin`: invalid{why: token, check} — токен не наш / повреждён / новее (`wire.token.TokenError`);
# failed{why: expired | version | link, need, detail}
INSTALLED_WINDOW_S: Final = 3600                 # «установлен» серверу — только в первый час после первого запуска
# полную обвязку после сопряжения спросить снова (ещё ставится, занята, временный отказ, не встала) — один срок на
# все случаи, как перезапуск юнита обвязки
INSTALL_RETRY_S: Final = 60
# сдвиг такта полной обвязки: прогон на свежем хосте ходит к зеркалам пакетов — повтор ровным шагом был бы маячком
INSTALL_JITTER_S: Final = 20
SETTINGS: Final = ()

PHASES: Final[tuple[Phase, ...]] = ("pairing", "accepted", "keyed", "linked", "refused", "done")
OPEN: Final[tuple[Phase, ...]] = ("pairing", "accepted", "keyed", "linked")     # сопряжение идёт
# обвязки ещё нет: документ сервера не применяется (ответ «занято, повтори»), хост не читается
BARE: Final[tuple[Phase, ...]] = ("pairing", "accepted", "keyed")
CONFIRMED: Final[tuple[Phase, ...]] = ("accepted", "keyed", "linked")          # код подтверждён, сопряжение идёт
# шлюз подключён командой и код подтверждён (сопряжение идёт или доведено) — правило первого аплинка: интерфейса
# аплинка нет — имя называет присланное; не истекает с первым документом — первый аплинк, не вставший сразу, ставят
# повтор документа и такт
JOINED: Final[tuple[Phase, ...]] = (*CONFIRMED, "done")

__all__ = ["BARE", "CONFIRMED", "JOINED", "Code", "INSTALLED_WINDOW_S", "INSTALL_JITTER_S", "INSTALL_RETRY_S", "JoinWhy", "OPEN",
           "PHASES", "Phase", "Progress", "SETTINGS", "Token"]
