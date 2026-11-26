"""Точка входа пакета: `python -m awgbot <часть>`.

`core` — процесс, владеющий хостом (awgbot/core/main.py). Агент и бот в этой
сборке ещё не собраны: запуск без части или с их именем отказывает одной
строкой в stderr с кодом 2 и ничего не трогает — systemd видит сбой, а не
молча работающий пустой процесс.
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
    word = "бот" if part == "bot" else "агент"
    print(f"[awg-bot] {word} этой сборки не собран", file=sys.stderr)
    sys.exit(2)
