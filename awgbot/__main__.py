"""Точка входа пакета: `python -m awgbot`.

Без аргумента — прежний старт: тонкая обёртка над awgbot.runtime.main.main(),
вся сборка и запуск там. С именем части — запуск этой части отдельным
процессом: `core` — процесс, владеющий хостом (awgbot/core/main.py); `agent` и
`bot` ещё не собраны — такой запуск отказывает с кодом 2 и ничего не трогает.
"""
import asyncio
import sys

PARTS = ("core", "agent", "bot")


async def main() -> None:
    """Прежний старт. Рантайм грузится здесь, а не при импорте: запуск с
    именем части не должен читать env и конфигурацию прежнего процесса."""
    from awgbot.runtime.main import main as run
    await run()


def _part(argv: list[str]) -> str | None:
    """Имя части из аргументов; не часть — `None` (прежний старт)."""
    return argv[1] if len(argv) > 1 and argv[1] in PARTS else None


def run_default() -> None:
    """Прежний старт до выхода. Фатальное, рассчитанное на человека, — одной
    строкой без трассировки, с ненулевым кодом (systemd видит сбой, Restart и
    StartLimit отработают): PreflightError и недоступный Telegram. Без Telegram бот
    выходит на каждом старте (опрос не начался), и полная трассировка сети на
    каждом перезапуске забивала журнал, ничего не добавляя к причине."""
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
    except Exception as e:
        from awgbot.runtime.main.common import exit_line
        line = exit_line(e)
        if line is not None:
            print(line, file=sys.stderr)
            sys.exit(1)
        raise


if __name__ == "__main__":
    part = _part(sys.argv)
    if part == "core":
        from awgbot.core.main import main as core_main       # прежний рантайм, его env и конфигурация не читаются
        sys.exit(core_main())
    if part is not None:
        print(f"[awg-bot] часть {part} отдельным процессом в этой версии не запускается", file=sys.stderr)
        sys.exit(2)
    run_default()
