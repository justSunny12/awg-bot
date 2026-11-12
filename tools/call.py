"""
tools/call.py — `awg-bot call <модуль.операция> [ключ=значение …] [--json]`:
операция агента от имени терминала сервера или шлюза (`cli:root`). Открыты все
чтения (права — политика агента) и из действий только код администратора,
выпуск и отзыв ключа API, подтверждение показа ждущих событий
(`notify.eventq.ack` — его зовёт `awg-bot events --pending`); на сервере ещё действия фильтра входа (`firewall.*`:
сверка, выключение, правка списка входа и прочих портов, проверка входа, её
подтверждение и откат — их же зовёт `awg-bot firewall`), на шлюзе — ответ на
вопрос канала и восстановление обвязки (`gw.answer`, `gw.repair`; здоровье
шлюза — `gw.health`); остальные действия с терминала закрыты — отказ «такой
операции у агента нет или терминалу она закрыта».

Аргументы — `ключ=значение`; значение читается как JSON (`profile=12`,
`routing=true`, `names='["a","b"]'`), а не прочитанное — строкой
(`name=Вера`); строка из цифр — в кавычках JSON (`name='"12"'`). Ответ — JSON
в stdout, код 0. Отказ — строка в stderr и код 1; не по форме — код 2;
агент не принимает команды — код 3. `--json` — для сценариев: ответ одной строкой, отказ — тоже
JSON в stdout (`{"error": {"name": …, "data": …}}`).

Действие идёт под ключом идемпотентности: оборвалось соединение после
отправки — команда повторяет его под тем же ключом, и агент второй раз его
не исполняет.
"""
from __future__ import annotations

import json
import sys
from typing import Any

from awgbot.proto import frame
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.fds import close_all
from tools import agentcli

USAGE = "usage: awg-bot call <модуль.операция> [ключ=значение …] [--json]"


def _value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def parse(argv: list[str]) -> tuple[str, dict[str, Any], bool]:
    """(операция, аргументы, вывод для сценариев); не по форме — `ValueError` со словами."""
    machine = "--json" in argv
    rest = [a for a in argv if a != "--json"]
    if not rest:
        raise ValueError(USAGE)
    op, pairs = rest[0], rest[1:]
    if not frame.valid_method(op) or "." not in op:
        raise ValueError(f"операция — модуль.операция, например access.whoami: {op}")
    params: dict[str, Any] = {}
    for pair in pairs:
        key, eq, raw = pair.partition("=")
        if not eq or not key:
            raise ValueError(f"аргумент — ключ=значение: {pair}")
        if key in params:
            raise ValueError(f"аргумент {key} назван дважды")
        params[key] = _value(raw)
    return op, params, machine


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    try:
        op, params, machine = parse(args)
    except ValueError as e:
        agentcli.say(str(e))
        return agentcli.RC_USAGE
    try:
        link = caller if caller is not None else agentcli.connect()
        result, fds = link.call(op, params)
        close_all(fds)                                   # дескриптор терминалу ни к чему: ответ — JSON
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        if machine:
            print(json.dumps({"error": {"name": e.name, "data": e.data}}, ensure_ascii=False))
        else:
            agentcli.say(agentcli.refusal(op, e, host=agentcli.where()))
        return agentcli.RC_REFUSED
    if machine:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return agentcli.RC_OK


if __name__ == "__main__":
    sys.exit(main())
