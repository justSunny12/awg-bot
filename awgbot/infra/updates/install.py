"""install.py — часть пакета updates (см. __init__): установка выпуска и её
служебные команды через службу хоста.

Установщик останавливает и заменяет сам сервис, поэтому идёт временным юнитом
вне его группы процессов. Запускает его служба хоста (`update.*`): агент
приносит архив дескриптором и подпись текстом, а принимать ли архив, решает
она — по ключам подписи установленной поставки. Процессов у агента нет.

Отказ службы хоста — `UpdateError` словами для человека: причина проверки
архива (слова — из договора `core/update/model`), «занята», «отказала» с
программой и хвостом её вывода. Гостевой экземпляр обновлением и службой
хоста не управляет и службу хоста не зовёт — тот же `UpdateError`.
"""
from __future__ import annotations

import logging
import re
import tempfile
from typing import Any, Callable, TypeVar

from awgbot.common import config
from awgbot.core.update.model import ARCHIVE_MAX, SIG_MAX, PrevData, denial
from awgbot.proto.errors import RemoteError

from .model import UpdateError

T = TypeVar("T")
log = logging.getLogger("awgbot.updates")

GUEST_REFUSED = "гостевой экземпляр обновлением хоста не управляет"
SERVICE_UNIT = "awg-bot.service"         # служба самого агента в реестре юнитов службы хоста
# Файл подписи длиннее предела подписью быть не может, а в вызов он не помещается. Решает всё
# равно служба хоста: ей уходит заведомо негодный текст — при ключах в поставке она откажет
# «файл подписи не по форме», без ключей подпись не читается вовсе.
_SIG_OVERSIZE = "?"
_SHA = re.compile(r"[0-9a-f]{64}")


def _update() -> Any:
    from awgbot.infra import coreclient
    return coreclient.update()


def _refusal(what: str, e: RemoteError) -> str:
    """Отказ службы хоста словами: общее начало и, если отказала программа, её имя и хвост вывода."""
    from awgbot.infra import corewords
    text = corewords.refusal(what, e)
    cmd, tail = e.data.get("cmd"), e.data.get("tail")
    if cmd:
        text += f" — {cmd}" + (f": {tail}" if tail else "")
    return text


def _words(what: str, e: RemoteError) -> str:
    if e.name == "denied":
        if e.data.get("why") == "guest":
            return GUEST_REFUSED
        why = denial(e.data)
        if why:
            return f"обновление отклонено: {why}"
    if e.name == "limit":
        return f"обновление отклонено: архив поставки больше {ARCHIVE_MAX >> 20} МБ"
    return _refusal(what, e)


def _core(what: str, call: Callable[[], T]) -> T:
    """Вызов службы хоста; отказ — `UpdateError` словами. Ветка гостя — у вызывающих, до обращения."""
    try:
        return call()
    except RemoteError as e:
        raise UpdateError(_words(what, e)) from None
    except ValueError as e:                              # аргумент не по договору — до соединения
        raise UpdateError(f"{what}: {e}") from None


def sig_text(sig: bytes | str | None) -> str:
    """Файл подписи — текстом для вызова: байты как есть (не ASCII — знаком
    замены: служба хоста такой не примет), длиннее предела — заведомо негодный."""
    if not sig:
        return ""
    text = sig if isinstance(sig, str) else bytes(sig).decode("ascii", "replace")
    return text if len(text) <= SIG_MAX else _SIG_OVERSIZE


def apply(blob: bytes, *, hold: object = "", sha256: str = "", sig: bytes | str | None = None) -> None:
    """Отдать поставку службе хоста: архив — дескриптором безымянного файла,
    подпись — текстом (`sig`; пусто — у выпуска её нет), `sha256` — то, что
    сверено с выпуском (download_asset), `hold` — шаг набора (id хода или
    команды): прежнее держится до фиксации или отката набора.

    Служба хоста проверяет архив и запускает `awg-bot update` временным юнитом
    вне группы процессов сервиса — установщик переживает его остановку. stdin
    установщика пуст: вопрос про очистку данных получит «нет».

    Отказ — `UpdateError` с причиной для человека: установщик не запущен,
    сервис работает на прежней версии."""
    if config.GUEST:
        raise UpdateError(GUEST_REFUSED)
    if _SHA.fullmatch(sha256 or "") is None:
        raise UpdateError("у поставки нет sha256, сверенного с выпуском, — обновление отклонено")
    step = hold if isinstance(hold, str) else ("1" if hold else "")
    try:
        with tempfile.TemporaryFile(prefix="awg-bot-update-") as f:
            f.write(blob)
            f.flush()
            got = _core("запуск обновления", lambda: _update().apply(f.fileno(), sig_text(sig), step, sha256))
    except OSError as e:
        raise UpdateError(f"не удалось записать поставку: {e}") from None
    if not got.signed:
        log.warning("обновление: v%s принят службой хоста без подписи — в установленной поставке нет ключей",
                    got.version)


def alive() -> None:
    """Новая версия на связи — фиксация обновления по отметке жизни
    (`awg-bot __update_guard --alive`); отказ — `UpdateError`."""
    if config.GUEST:
        raise UpdateError(GUEST_REFUSED)
    _core("фиксация обновления", lambda: _update().alive())


def commit() -> None:
    """Набор зафиксирован — удержанное прежнее прочь (`awg-bot __update_commit`)."""
    if config.GUEST:
        raise UpdateError(GUEST_REFUSED)
    _core("фиксация набора", lambda: _update().commit())


def revert() -> None:
    """Откат набора — прежние код и окружение на место (`awg-bot __update_revert`)."""
    if config.GUEST:
        raise UpdateError(GUEST_REFUSED)
    _core("откат набора", lambda: _update().revert())


def revert_ready() -> bool:
    """Есть ли на что откатиться (`awg-bot __update_revert --check`); не
    узнать — `UpdateError`: что с этим делать, решает вызывающий."""
    if config.GUEST:
        raise UpdateError(GUEST_REFUSED)
    return bool(_core("проверка отката", lambda: _update().revert_ready()))


def prev_sweep() -> PrevData:
    """Уборка снимка данных прежней версии по сроку (`awg-bot
    __prev_data_sweep`): что со снимком теперь — `state` (`none`, `pending`,
    `kept`, `dropped` — убран этим вызовом, `busy`), `version`, `until`.
    Не узнать — `UpdateError`."""
    if config.GUEST:
        raise UpdateError(GUEST_REFUSED)
    return _core("уборка снимка данных", lambda: _update().prev_sweep())


def restart_service() -> None:
    """Перезапустить службу самого агента: приказ ставит в очередь служба
    хоста (`systemctl --no-block restart`), ответ приходит раньше остановки;
    отказ — `UpdateError`."""
    if config.GUEST:
        raise UpdateError(GUEST_REFUSED)

    def call() -> None:
        from awgbot.infra import coreclient
        coreclient.unit().restart(SERVICE_UNIT)
    _core("перезапуск бота", call)
