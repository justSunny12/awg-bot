"""cli.py — вход части установщика: `python -m awgbot.upgrade42 <команда> [ключи]` от root.

Правила входа:
- одна команда — одно действие; вывод — строки `КЛЮЧ=значение` в stdout (разбирает sh построчно), слова для
  человека — только `say`; секретов, значений настроек и путей к секретам в выводе нет;
- коды выхода: `0` — сделано / можно; `3` — отказ по правилу (первая строка `REFUSE=<код PreWhy|StepWhy>`, далее
  поля отказа `NAME=…` — имя таблицы, ключа, файла без значения); `4` — «не узнать» (служба хоста, сервер, файл не
  прочитан: строка `WHY=…`); `1` — сбой программы (последняя строка stderr — текст системы, `≤ 500`);
- импорты по командам закрыты (сторож): `check`, `probe`, `say`, `words`, `back-plan` — только стандартная
  библиотека, модули пакета `model`, `journal`, `wire`, `reasons`, `words42`, `source`, `catalog42`, `check` и
  `awgbot.agent.wire` (`envelope`, `keys`, `gwchan.kinds`, `gwchan.forms`, `gwchan.link`) — их исполняет
  **окружение 4.2.0** (вторая половина до сборки окружения 5.0.0; возврат — окружение из снимка всегда есть);
  `move`, `verify`, `losses`, `tables`, `lease-start` — окружение 5.0.0;
- база 4.2.x открывается только на чтение (`file:…?mode=ro`, модуль `source/db.py` — единственный в пакете с
  `sqlite3`); база 5.0.0 — ядром агента (`kernel.db.Kernel`, `kernel.schema`, `kernel.state.State`).

| команда | когда | что делает | вывод |
|---|---|---|---|
| `check --role server|gateway [--digest-typed]` | S1 / G2 (живые файлы 4.2.x, служба 4.2.0 остановлена) | предусловия данных `PreWhy` (сервер — S1; шлюз — G2, кроме пробы) | `0`; `3` + `REFUSE=`; на сервере ещё `INVITE=none|live|expired` и `INVITE_ROLE=inviter|acceptor` (признак S1a) |
| `probe --conf <конфиг линка 4.2.x> --addr <адрес сервера в линке> --port <порт канала> --agent <выпуск 4.2.x>` | G2 | приветствие прежней формы с `u42: "probe"`, ответ ≤ `PROBE_S` | `SERVER=5x` (`0`); `REFUSE=server42` + `SERVER_VERSION=…` (`3`); `WHY=connect|timeout|broken` (`4`) |
| `move --role server|gateway --snapshot <каталог> --stage <каталог> [--gates yes|no] [--invite <invite.json>] --copy-at <момент> --hod-why button|terminal` | S6 / G5 | перенос в `stage`, затем сверка; журнал хода (`hod.json`) или шлюза (`gw.json`, `started`) — в `stage` | `0` + `PROFILES=`, `DEVICES=`, `GATEWAYS=`, `BLOCKS=`, `UNKNOWN=`, `DROPPED_LINES=`; `3` + `REFUSE=move` + `TABLE=`/`CHECK=` |
| `verify --stage <каталог>` | S6 (после перестановки) / G5 | итог на местах 5.0.0 читается: целостность, внешние ключи, номер схемы, ключи с владельцем, файлы частей разбором настроек 5.0.0 | `0` / `3` + `REFUSE=move` |
| `tables` | S8 | чтения службы хоста классом `cli`: готовность таблиц 5.0.0 | `DROP=ready|wait`, `ROUTE=…`, `DNS=…`, `GUARD=…`, `NAT=…`, `SSH_RULE=ready|wait` (`0`); служба хоста молчит — `4` |
| `lease-start` | G7 | журнал шлюза: `started` → `waiting`, `lease_until = сейчас + LEASE_START_S` | `LEASE_UNTIL=<момент>` |
| `back-plan --role server|gateway --why <PreWhy|StepWhy> [--live] [--slot N --member-why <MemberWhy>]` | R1 (код 5.0.0 ещё на месте; окружение 4.2.0 из снимка); с `--live` — отказ начать (S1–S3, G1–G3): журнала ещё нет, запись хода 4.2.0 и команда шлюза берутся из живой базы 4.2.x | план записей формы 4.2.x (`rec42.json` в `journal.RUN`) и слова итога для `say42.py` (`say42.txt`) — по журналу хода / шлюза (или живой базе) и `words42` | `PLAN=<путь>`, `SAY=<путь|none>` |
| `losses` | `awg-bot rollback` до вопроса | сверка базы 5.0.0 со снимком: заведено профилей и устройств после обновления; слоты без снимка (подключены или переустановлены на 5.0.0) | `PROFILES_NEW=`, `DEVICES_NEW=`, `TAKEN_AT=<момент снимка>`, `GATEWAYS=<имена через ,>`; `3` + `REFUSE=gw_none` + `SLOT=` |
| `words` | S3 (до перестановки кода — окружение 4.2.0) | `words42.json` — шаблоны всех строк части установщика, записей 4.2.x и сообщений кодом 4.2.0 | файл в `journal.RUN` |
| `say <код> [ключ=значение …]` | S1–S3 (до копии частей в `run/`) | одна строка терминала по коду (`words42`) | строка |
"""
from __future__ import annotations

from typing import Final, Sequence

EXIT_OK: Final = 0
EXIT_FAIL: Final = 1
EXIT_REFUSE: Final = 3
EXIT_UNKNOWN: Final = 4


def main(argv: Sequence[str] | None = None) -> int:
    """Разбор команды и ключей; незнакомая команда или ключ — `2` (как `argparse`)."""
    ...


__all__ = ["EXIT_FAIL", "EXIT_OK", "EXIT_REFUSE", "EXIT_UNKNOWN", "main"]
