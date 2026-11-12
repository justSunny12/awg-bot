"""model.py — типы договора модуля update и слова причин отказа."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.core.verify import SIG_MAX
from awgbot.core.verify import WORDS as _SIGN_WORDS
from awgbot.proto.types import Max, Min

ARCHIVE_MAX = 256 << 20                  # байт архива поставки: настоящий — десятки мегабайт
HOLD = 16                                # знаков в шаге набора — столько читает установщик
Hold = Annotated[str, Max(HOLD)]         # шаг набора: латиница и цифры; пусто — не шаг набора
Sha256 = Annotated[str, Min(64), Max(64)]    # sha256 строчными hex
SigText = Annotated[str, Max(SIG_MAX)]   # текст файла подписи; пусто — подписи у выпуска нет
Version = Annotated[str, Max(32)]
PrevState = Literal["none", "pending", "kept", "dropped", "busy"]   # слово итога `__prev_data_sweep`
PATH_MAX = 256                           # знаков в пути файла восстановления: каталог копий и имя файла
HostPath = Annotated[str, Max(PATH_MAX)]  # полный путь файла на хосте; пусто — файла нет


@dataclass(frozen=True)
class Accepted:
    """Архив принят, установщик запущен: версия из архива, его sha256 (посчитан
    на месте) и принят ли он по подписи (`False` — в поставке ещё нет ключей,
    архив принят по sha256, названному агентом)."""
    version: Version
    sha256: Sha256
    signed: bool


@dataclass(frozen=True)
class PrevData:
    """Снимок данных прежней версии после уборки по сроку: `none` — снимка
    нет; `pending` — обновление ещё не зафиксировано; `kept` — хранится до
    `until`; `dropped` — убран этим вызовом; `busy` — идёт обновление,
    фиксация или откат (уборка — в следующий раз). `version` — версия, чьи
    данные в снимке (пусто — снимка нет либо версия в нём не записана),
    `until` — секунды эпохи, до которых снимок хранится (только у `kept`,
    иначе 0)."""
    state: PrevState
    version: Version
    until: Annotated[int, Min(0)]


# причина отказа `denied` → слова для человека: коды проверки подписи и свои
NO_SIG: Final = "no_sig"
WORDS: Final[Mapping[str, str]] = {
    **_SIGN_WORDS,
    NO_SIG: "у выпуска нет файла подписи",
}
# причина отказа `denied` запуска восстановления (`restore`): слова для человека — у вызывающего
RESTORE_COPY: Final = "copy"             # файл копии не по правилу: не в каталоге копий, ссылка, не обычный файл
RESTORE_RELEASE: Final = "release"       # архив выпуска копии не по тому же правилу
RESTORE_VERSION: Final = "version"       # версия выпуска копии не по форме
INSTALL_BUSY: Final = "install_busy"     # идёт установка, фиксация или откат (замок установки занят)
# без ключей в поставке подписи нет вовсе: тот же код `sha_mismatch` значит иное
UNSIGNED_SHA: Final = "архив не тот, что сверен с выпуском (sha256 не совпал)"


def denial(data: Mapping[str, object]) -> str:
    """Слова причины по данным отказа `denied`; незнакомая причина — её код."""
    why = str(data.get("why") or "")
    if why == "sha_mismatch" and data.get("signed") is False:
        return UNSIGNED_SHA
    return WORDS.get(why, why)


__all__ = ["ARCHIVE_MAX", "HOLD", "SIG_MAX", "PATH_MAX", "Hold", "Sha256", "SigText", "Version", "HostPath", "Accepted",
           "PrevState", "PrevData", "NO_SIG", "WORDS", "UNSIGNED_SHA", "RESTORE_COPY", "RESTORE_RELEASE",
           "RESTORE_VERSION", "INSTALL_BUSY", "denial"]
