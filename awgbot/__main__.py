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


if __name__ == "__main__":
    part = _part(sys.argv)
    if part == "core":
        from awgbot.core.main import main as core_main       # прежний рантайм, его env и конфигурация не читаются
        sys.exit(core_main())
    if part is not None:
        print(f"[awg-bot] часть {part} отдельным процессом в этой версии не запускается", file=sys.stderr)
        sys.exit(2)
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
    except Exception as e:
        # PreflightError и прочие фатальные — печатаем ЧИСТО (без трейсбека):
        # сообщение рассчитано на чтение человеком в `journalctl -u awg-bot`.
        # Ненулевой код → systemd видит сбой (Restart/StartLimit отработают).
        from awgbot.runtime.preflight import PreflightError
        if isinstance(e, PreflightError):
            print(f"[awg-bot] {e}", file=sys.stderr)
            sys.exit(1)
        raise
