"""awggen.py — поколение AmneziaWG этого хоста: файл состояния хоста `ключ=значение`.

Файл — состояние хоста, а не агента: его пишут установщик (теги собранного модуля ядра и
тулзов), подготовка переезда профилей (цель переезда) и его финал (поколение основного
интерфейса).
Нет файла — первое поколение без переезда: так стоят установки до появления манифеста.
Запись — файлом целиком с сохранением строк, которые пишет установщик, подменой: крах
посреди записи не оставит пустой файл, который установщик прочёл бы как поколение 0.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.core.host._res import AWG_STATE
from awgbot.core.host.model import MODVER, AwgGen
from awgbot.core.os.host import Host, read_failed, write_failed
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

APPLIED: Final = "AWG_GENERATION_APPLIED"
TARGET: Final = "AWG_GENERATION_TARGET"
BUILT: Final = "AWG_MODULE_TAG_BUILT"
FLOOR: Final = 1                          # поколение всех установок до появления манифеста
GEN_MAX: Final = 1000
MODE: Final = 0o644                       # установщик читает файл и без прав root
HEAD: Final = ("# awg-bot: поколение AmneziaWG на этом хосте. Файл ведут установщик\n"
               "# и финал переезда профилей; руками править незачем.\n")


def parse(text: str) -> dict[str, str]:
    """Строки `КЛЮЧ=значение` (кавычки вокруг значения снимаются), комментарии и пустые — мимо."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def render(values: dict[str, str]) -> bytes:
    return (HEAD + "".join(f"{k}={v}\n" for k, v in sorted(values.items()))).encode("utf-8")


def _gen(raw: str | None) -> int | None:
    return int(raw) if raw is not None and raw.isascii() and raw.isdigit() and 1 <= int(raw) <= GEN_MAX else None


class AwgGenFile:
    def __init__(self, host: Host, path: str = AWG_STATE) -> None:
        self._host: Final = host
        self._path: Final = path

    def get(self) -> AwgGen:
        values = self._read()
        if values is None:
            return AwgGen(FLOOR, None, "")
        applied = _gen(values.get(APPLIED))
        if APPLIED in values and applied is None:
            log.warning("поколение AWG в %s не по форме (%r) — считаю первым", self._path, values[APPLIED][:16])
        return AwgGen(applied if applied is not None else FLOOR, _gen(values.get(TARGET)),
                      values.get(BUILT, "")[:MODVER])

    def put(self, applied: int, target: int | None) -> bool:
        try:
            raw: bytes | None = self._host.read(self._path)
        except (FileNotFoundError, NotADirectoryError):      # звено пути — не каталог: файла нет и быть не может
            raw = None
        except OSError as e:
            raise read_failed(self._path, e) from None
        except ApiError:
            raise ApiError("failed", {"why": "read", "path": self._path}) from None
        values = parse(raw.decode("utf-8", "replace")) if raw is not None else {}
        values[APPLIED] = str(int(applied))
        if target is None:
            values.pop(TARGET, None)
        else:
            values[TARGET] = str(int(target))
        body = render(values)
        if body == raw:
            return False
        try:
            self._host.write(self._path, body, mode=MODE)
        except OSError as e:
            raise write_failed(self._path, e) from None
        log.info("поколение AWG: применено %d, цель %s", applied, target if target is not None else "—")
        return True

    def _read(self) -> dict[str, str] | None:
        try:
            return parse(self._host.read(self._path).decode("utf-8", "replace"))
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            raise read_failed(self._path, e) from None
        except ApiError:                                     # длиннее предела чтения: файл не наш
            raise ApiError("failed", {"why": "read", "path": self._path}) from None
