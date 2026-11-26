"""
tools/actions.py — `awg-bot actions [--actor …] [--op …] [--since …] [--limit N]`:
журнал действий — кто, что и когда менял через агента.

В журнале — действия людей и их программ: из бота (`telegram:<id>`), из
терминала сервера (`cli:root`), по ключу API (`apikey:<id>`); такты и
автоматы самого агента в него не пишутся. Пишет его сокет агента: сейчас в
журнале — действия команд терминала (`cli:root`); вызовы из бота идут мимо
сокета и в журнал пока не попадают. Строка — момент, актор, операция, цель
и исход (`ok` или код отказа); аргументов действия в журнале нет. Срок
хранения — `history.action_log_days` (app.yaml), убирает ежедневная очистка
истории; на шлюзе — своя суточная уборка (03:20) вместе с исходами повторов.

Команда читает базу сама, в режиме только чтения, и сокета не ждёт: журнал
нужен и тогда, когда служба лежит. Писать в базу ей нечем — соединение
открыто с запретом записи.

  --actor A    актор целиком (telegram:123, cli:root) или поставщик (telegram)
  --op O       операция целиком (devices.add) или модуль (devices)
  --since T    не раньше момента: ДД.ММ.ГГГГ или ДД.ММ.ГГГГ ЧЧ:ММ (время хоста)
  --limit N    сколько последних строк показать (по умолчанию 50)

Строки — по времени, последняя внизу.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Final

from awgbot.agent.kernel.actlog import stamp
from awgbot.agent.kernel.db import Kernel
from tools._timeutil import timeutil
from awgbot.render.timeutil.fmt import fmt_dt_ui
from tools import agentcli

USAGE = "usage: awg-bot actions [--actor <актор>] [--op <операция>] [--since ДД.ММ.ГГГГ[ ЧЧ:ММ]] [--limit N]"
LIMIT: Final = 50
LIMIT_MAX: Final = 100_000
TABLE: Final = "action_log"


def _read_only(conn: Any) -> bool:
    """Обращение ядра на каждое новое соединение: запрет записи до его закрытия."""
    conn.execute("PRAGMA query_only = ON")
    return True


def parse(argv: list[str]) -> dict[str, Any]:
    """Флаги команды; не по форме — `ValueError` со словами."""
    want: dict[str, Any] = {"actor": "", "op": "", "since": "", "limit": LIMIT}
    names = {"--actor": "actor", "--op": "op", "--since": "since", "--limit": "limit"}
    i = 0
    while i < len(argv):
        flag, eq, val = argv[i].partition("=")
        if flag not in names:
            raise ValueError(USAGE)
        if not eq:
            if i + 1 >= len(argv):
                raise ValueError(f"{flag}: нет значения")
            i += 1
            val = argv[i]
        want[names[flag]] = val
        i += 1
    try:
        limit = int(want["limit"])
    except ValueError:
        raise ValueError(f"--limit: целое число, а не {want['limit']}") from None
    if not 1 <= limit <= LIMIT_MAX:
        raise ValueError(f"--limit: от 1 до {LIMIT_MAX}")
    want["limit"] = limit
    if want["since"]:
        try:
            want["since"] = stamp(timeutil.parse_dt_sec(want["since"]))
        except ValueError:
            raise ValueError(f"--since: ДД.ММ.ГГГГ или ДД.ММ.ГГГГ ЧЧ:ММ, а не {want['since']}") from None
    return want


def _where(want: dict[str, Any]) -> tuple[str, list[Any]]:
    """Условие выборки. Префикс сравнивается подстрокой, а не LIKE: в именах
    операций есть «_», а LIKE прочёл бы его как любой знак."""
    cond: list[str] = []
    args: list[Any] = []
    for col, sep in (("actor", ":"), ("op", ".")):
        val = want[col]
        if val:
            cond.append(f"({col} = ? OR substr({col}, 1, ?) = ?)")
            args += [val, len(val) + 1, val + sep]
    if want["since"]:
        cond.append("at >= ?")                               # моменты одного смещения сравниваются строкой
        args.append(want["since"])
    return (" WHERE " + " AND ".join(cond)) if cond else "", args


def rows(db: str, want: dict[str, Any]) -> list[Any] | None:
    """Последние строки журнала по условию, по времени; `None` — журнала в базе нет."""
    kernel = Kernel(db, on_connect=(_read_only,))
    try:
        conn = kernel.conn()
        with kernel.snapshot():
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                            (TABLE,)).fetchone() is None:
                return None
            where, args = _where(want)
            got = conn.execute(f"SELECT at, actor, op, target, outcome FROM {TABLE}{where} "
                               "ORDER BY id DESC LIMIT ?", (*args, want["limit"])).fetchall()
        return list(reversed(got))
    finally:
        kernel.close()


def line(row: Any) -> str:
    try:
        at = fmt_dt_ui(timeutil.parse_iso(str(row["at"])), year=True, label=False)
    except ValueError:
        at = str(row["at"])
    parts = [at, str(row["actor"]), str(row["op"])]
    if row["target"]:
        parts.append(str(row["target"]))
    parts.append(str(row["outcome"]))
    return " · ".join(parts)


def main(argv: list[str] | None = None, *, db: str | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    try:
        want = parse(args)
    except ValueError as e:
        agentcli.say(str(e))
        return agentcli.RC_USAGE
    if db is None:
        from awgbot.common import config
        db = str(config.DB_PATH)
    if not Path(db).is_file():
        # Открытие несуществующего файла создало бы пустую базу на месте рабочей.
        agentcli.say(f"базы {db} нет — служба ещё не запускалась")
        return agentcli.RC_REFUSED
    try:
        got = rows(db, want)
    except Exception as e:                               # noqa: BLE001 — база занята, повреждена, нет прав
        agentcli.say(f"журнал действий не прочитан: {e}")
        return agentcli.RC_REFUSED
    if got is None:
        agentcli.say("журнала действий в этой базе нет — служба этой версии ещё не запускалась")
        return agentcli.RC_REFUSED
    if not got:
        print("в журнале действий таких строк нет")
        return agentcli.RC_OK
    for row in got:
        print(line(row))
    return agentcli.RC_OK


if __name__ == "__main__":
    sys.exit(main())
