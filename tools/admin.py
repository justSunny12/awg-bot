"""
tools/admin.py — `awg-bot admin code [--add | --replace]`: код администратора.

Код выпускает агент (`identity.admin_code`), первый живёт сутки (его выпускает
установка), остальные — десять минут, а предъявляют его боту в Telegram:
аккаунт, приславший код, становится администратором. Код печатается один раз и только в stdout: в журнал
службы, в журнал действий и в журнал этой команды он не попадает (в базе —
только его хэш), «показать снова» — выпустить новый, прежний гаснет.

  без флага   администратора ещё нет (установка): код назначит его;
              назначен — отказ с подсказкой про флаги
  --add       код добавит администратору ещё один аккаунт Telegram
  --replace   код привяжет новый аккаунт и отвяжет все прежние аккаунты
              Telegram администратора; доступ от root на сервере и ключи API
              остаются

Флаги меняют доступ к уже назначенному администратору, поэтому каждый — с
подтверждением: набрать имя этого сервера. Подтвердить можно только в
терминале: без него (труба, сценарий) — отказ, код не выпускается. Обхода
подтверждения ключом нет.
"""
from __future__ import annotations

import sys
from typing import TextIO

from awgbot.agent.identity.model import ADMIN_CODE_S, ADMIN_EXISTS, ADMIN_FIRST_CODE_S, NO_ADMIN, AdminMode, Issued
from awgbot.proto.errors import RemoteError
from awgbot.render.units import plural_ru
from tools import agentcli

USAGE = "usage: awg-bot admin code [--add | --replace]"
OP = "identity.admin_code"

_ASK = {
    "add": "Код добавит администратору ещё один аккаунт Telegram.",
    "replace": ("Код отвяжет все прежние аккаунты Telegram администратора и привяжет новый. "
                "Доступ от root на сервере останется."),
}


_DAY = 86400


def _span(seconds: int) -> str:
    """Срок кода после «в течение»: целые сутки — сутками, иначе минутами."""
    if seconds % _DAY == 0:
        n = seconds // _DAY
        return "суток" if n == 1 else f"{n} суток"
    n = seconds // 60
    return f"{n} {plural_ru(n, 'минуты', 'минут', 'минут')}"


def _hint(mode: AdminMode) -> str:
    if mode == "add":
        return f"Пришли его боту в Telegram с аккаунта, который нужно добавить, в течение {_span(ADMIN_CODE_S)}"
    if mode == "replace":
        return (f"Пришли его боту в Telegram с нового аккаунта в течение {_span(ADMIN_CODE_S)} — прежние аккаунты "
                "будут отвязаны")
    return f"Пришли его боту в Telegram в течение {_span(ADMIN_FIRST_CODE_S)} — этот аккаунт станет администратором"


def _mode(argv: list[str]) -> AdminMode | None:
    if not argv or argv[0] != "code":
        return None
    flags = argv[1:]
    if flags == []:
        return "first"
    if flags == ["--add"]:
        return "add"
    if flags == ["--replace"]:
        return "replace"
    return None


def _confirmed(mode: AdminMode, stdin: TextIO | None) -> bool:
    """Подтверждение флага набранным именем сервера; без терминала — отказ."""
    if not agentcli.terminal(stdin):
        agentcli.say("подтверждение возможно только в терминале — запусти команду в SSH-сессии. "
                     "Код не выпущен")
        return False
    host = agentcli.hostname()
    got = agentcli.typed(f"{_ASK[mode]} Для подтверждения набери имя этого сервера ({host}):", stdin)
    if got != host:
        agentcli.say("имя не совпало — код не выпущен, ничего не менялось")
        return False
    return True


def _refused(e: RemoteError) -> str:
    why = e.data.get("why")
    if e.name == "failed" and why == ADMIN_EXISTS:
        return ("Администратор уже назначен. Добавить аккаунт — sudo awg-bot admin code --add, "
                "заменить потерянный — sudo awg-bot admin code --replace")
    if e.name == "failed" and why == NO_ADMIN:
        return "Администратор ещё не назначен — код без флага: sudo awg-bot admin code"
    return agentcli.refusal(OP, e)


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None,
         stdin: TextIO | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    mode = _mode(args)
    if mode is None:
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    if mode != "first" and not _confirmed(mode, stdin):
        return agentcli.RC_REFUSED
    try:
        link = caller if caller is not None else agentcli.connect()
        issued: Issued = agentcli.identity(link).admin_code(mode)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        agentcli.say(_refused(e))
        return agentcli.RC_REFUSED
    print(f"Код администратора: {issued.code}")
    print(_hint(mode))
    return agentcli.RC_OK


if __name__ == "__main__":
    sys.exit(main())
