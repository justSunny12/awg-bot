"""Точка входа пакета: `python -m awgbot <часть>`.

`core` — процесс, владеющий хостом (awgbot/core/main.py); `agent` — процесс
агента (awgbot/agent/main.py), окружение юнита он читает сам; `agent restore` — вход
слияния восстанавливаемой копии вне процесса агента (awgbot/agent/restore.py), его зовёт
сценарий восстановления; `bot` — процесс бота (awgbot/bot/main.py), токен он
берёт из окружения юнита. Запуск без части отказывает одной строкой в stderr с
кодом 2 и ничего не трогает — systemd видит сбой, а не молча работающий пустой
процесс.
"""
import sys

PARTS = ("core", "agent", "bot")


def _part(argv: list[str]) -> str | None:
    """Имя части из аргументов; не часть — `None`."""
    return argv[1] if len(argv) > 1 and argv[1] in PARTS else None


if __name__ == "__main__":
    part = _part(sys.argv)
    if part == "core":
        from awgbot.core.main import main as core_main
        sys.exit(core_main())
    if part == "agent" and sys.argv[2:3] == ["restore"]:
        from awgbot.agent.restore import main as restore_main
        sys.exit(restore_main())
    if part == "agent":
        from awgbot.agent.main import main as agent_main
        sys.exit(agent_main())
    if part == "bot":
        from awgbot.bot.main import main as bot_main
        sys.exit(bot_main())
    print(f"[awg-bot] нужна часть: {' | '.join(PARTS)}", file=sys.stderr)
    sys.exit(2)
