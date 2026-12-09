"""Настройки модуля из словаря теста: объект на месте `Base.conf` (протокол `kernel.conf.Conf`).

`DictConf(SETTINGS, {"app.updates.poll_hour": 4})` — действующие значения объявленных настроек
модуля: названное тестом, прочее — умолчание объявления. Сверка — та же, что у договора:

- ключ словаря теста, которого модуль не объявил, — `AssertionError` (опечатка теста не должна
  тихо оставить умолчание);
- секретное объявление (`secret=True`) через `Conf` не читается и не пишется — `AssertionError`
  (секреты — у `kernel.secretfile.SecretFile`);
- `get`/`put` объявления не из перечня модуля — `AssertionError` (модуль читает только своё).

`put` модуля — запись владельца: значение сразу действует, запись видна в `puts`. `change(key, value)` —
слово теста «настройку изменили» (операцией `settings.set` или правкой файла руками): значение
действует, а обвязка зовёт `on_change` (стенд передаёт его планировщику: пересчёт `rethink` и
«разбудить такт»).
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence, TypeVar

from awgbot.agent.kernel.conf import Declared

V = TypeVar("V")


class DictConf:
    def __init__(self, declared: Sequence[Declared[Any]], values: Mapping[str, object] | None = None, *,
                 tz: str = "Europe/Moscow") -> None:
        self._declared = {d.key: d for d in declared}
        if len(self._declared) != len(declared):
            raise AssertionError("ключ настройки объявлен дважды")
        self._values: dict[str, object] = {}
        for key, value in (values or {}).items():
            self._own(key)
            self._values[key] = value
        self._tz = tz
        self.puts: list[tuple[str, object]] = []
        self.on_change: Callable[[tuple[str, ...]], None] | None = None

    def _own(self, key: str) -> Declared[Any]:
        decl = self._declared.get(key)
        if decl is None:
            raise AssertionError(f"настройка {key!r} модулем не объявлена")
        if decl.secret:
            raise AssertionError(f"{key}: секрет через настройки не читается и не пишется")
        return decl

    # ── Conf ─────────────────────────────────────────────────────────────────
    def get(self, decl: Declared[V]) -> V:
        self._own(decl.key)
        value: Any = self._values.get(decl.key, decl.default)
        return value                                       # type: ignore[no-any-return]

    def put(self, decl: Declared[V], value: V) -> None:
        self._own(decl.key)
        self._values[decl.key] = value
        self.puts.append((decl.key, value))

    def tz(self) -> str:
        return self._tz

    def tz_put(self, tz: str) -> None:
        """Пояс показа сменили: чтения «сейчас» модулем идут уже в новом поясе."""
        self._tz = tz

    # ── слово теста ──────────────────────────────────────────────────────────
    def change(self, key: str, value: object) -> None:
        """Настройку изменили мимо модуля (экран настроек, правка файла)."""
        self._own(key)
        self._values[key] = value
        if self.on_change is not None:
            self.on_change((key,))


__all__ = ["DictConf"]
