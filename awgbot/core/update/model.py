"""model.py — типы договора модуля update и слова причин отказа."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Mapping

from awgbot.core.verify import SIG_MAX
from awgbot.core.verify import WORDS as _SIGN_WORDS
from awgbot.proto.types import Max, Min

ARCHIVE_MAX = 256 << 20                  # байт архива поставки: настоящий — десятки мегабайт
HOLD = 16                                # знаков в шаге набора — столько читает установщик
Hold = Annotated[str, Max(HOLD)]         # шаг набора: латиница и цифры; пусто — не шаг набора
Sha256 = Annotated[str, Min(64), Max(64)]    # sha256 строчными hex
SigText = Annotated[str, Max(SIG_MAX)]   # текст файла подписи; пусто — подписи у выпуска нет
Version = Annotated[str, Max(32)]


@dataclass(frozen=True)
class Accepted:
    """Архив принят, установщик запущен: версия из архива, его sha256 (посчитан
    на месте) и принят ли он по подписи (`False` — в поставке ещё нет ключей,
    архив принят по sha256, названному агентом)."""
    version: Version
    sha256: Sha256
    signed: bool


# причина отказа `denied` → слова для человека: коды проверки подписи и свои
NO_SIG: Final = "no_sig"
WORDS: Final[Mapping[str, str]] = {
    **_SIGN_WORDS,
    NO_SIG: "у выпуска нет файла подписи",
}
# без ключей в поставке подписи нет вовсе: тот же код `sha_mismatch` значит иное
UNSIGNED_SHA: Final = "архив не тот, что сверен с выпуском (sha256 не совпал)"


def denial(data: Mapping[str, object]) -> str:
    """Слова причины по данным отказа `denied`; незнакомая причина — её код."""
    why = str(data.get("why") or "")
    if why == "sha_mismatch" and data.get("signed") is False:
        return UNSIGNED_SHA
    return WORDS.get(why, why)


__all__ = ["ARCHIVE_MAX", "HOLD", "SIG_MAX", "Hold", "Sha256", "SigText", "Version", "Accepted",
           "NO_SIG", "WORDS", "UNSIGNED_SHA", "denial"]
