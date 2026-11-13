"""updinstall.py — установка выпуска, её служебные команды и запуск
восстановления из резервной копии через службу хоста: прежние имена над телом
модуля агента (`awgbot/agent/updates/self/install.py`).

Тело отказывает кодом (`Refused`); здесь — слова для человека: `UpdateError`
с причиной проверки архива (слова — из договора `core/update/model`), «занята»,
«отказала» с программой и хвостом её вывода. Служба хоста — клиентом процесса
(`infra/coreclient`) в момент вызова, гостевой экземпляр — по настройкам
установки в момент вызова: обновлением и службой хоста он не управляет и
службу хоста не зовёт — тот же `UpdateError`.

Прежний слой зовёт функции по имени модуля в момент вызова (`updinstall.apply`,
`updinstall.restore`): подмена имени модуля видна всем вызывающим.
"""
from __future__ import annotations

from typing import Any, Callable, TypeVar

from awgbot.agent.updates.github.release import UpdateError
from awgbot.agent.updates.self import install as _body
from awgbot.agent.updates.self.install import _SHA, _SIG_OVERSIZE, SERVICE_UNIT, Refused, sig_text
from awgbot.common import config
from awgbot.core.update.model import (ARCHIVE_MAX, INSTALL_BUSY, RESTORE_COPY, RESTORE_RELEASE, RESTORE_VERSION,
                                      PrevData, denial)
from awgbot.proto.errors import RemoteError

T = TypeVar("T")

GUEST_REFUSED = "гостевой экземпляр обновлением хоста не управляет"
GUEST_RESTORE = "гостевой экземпляр восстановлением хоста не управляет"
# что звали — началом строки отказа
_WHAT = {"apply": "запуск обновления", "alive": "фиксация обновления", "commit": "фиксация набора",
         "revert": "откат набора", "revert_ready": "проверка отката", "prev_sweep": "уборка снимка данных",
         "restart": "перезапуск бота", "restore": "запуск восстановления"}
# отказ службы хоста запуску восстановления (`denied{why}`) — словами
_RESTORE_DENIED = {INSTALL_BUSY: "сейчас идёт обновление, фиксация или откат",
                   RESTORE_COPY: "файл копии не в каталоге резервных копий или не обычный файл",
                   RESTORE_RELEASE: "архив выпуска копии не в каталоге резервных копий или не обычный файл",
                   RESTORE_VERSION: "версия выпуска копии не по форме"}


class _Core:
    """Служба хоста для тела: клиент процесса и признак гостя — в момент вызова."""

    def guest(self) -> bool:
        return bool(config.GUEST)

    def update(self) -> Any:
        if config.GUEST:                                 # тело отказывает гостю раньше; порт — вторым замком
            raise Refused("guest")
        from awgbot.infra import coreclient
        return coreclient.update()

    def unit(self) -> Any:
        if config.GUEST:
            raise Refused("guest")
        from awgbot.infra import coreclient
        return coreclient.unit()


CORE = _Core()


def _refusal(what: str, e: RemoteError) -> str:
    """Отказ службы хоста словами: общее начало и, если отказала программа, её имя и хвост вывода."""
    from awgbot.infra import corewords
    text = corewords.refusal(what, e)
    cmd, tail = e.data.get("cmd"), e.data.get("tail")
    if cmd:
        text += f" — {cmd}" + (f": {tail}" if tail else "")
    return text


def _restore_words(what: str, e: RemoteError) -> str:
    if e.name == "denied":
        why = str(e.data.get("why") or "")
        return f"восстановление отклонено: {_RESTORE_DENIED.get(why, why)}"
    return _refusal(what, e)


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


def words(e: Refused) -> str:
    """Отказ тела — словами для человека."""
    what = _WHAT.get(str(e.what or ""), "")
    if e.why == "guest":
        return GUEST_RESTORE if e.what == "restore" else GUEST_REFUSED
    if e.why == "no_sha":
        return "у поставки нет sha256, сверенного с выпуском, — обновление отклонено"
    if e.why == "write":
        return f"не удалось записать поставку: {e.error}"
    if e.why == "remote" and isinstance(e.error, RemoteError):
        return (_restore_words if e.what == "restore" else _words)(what, e.error)
    return f"{what}: {e.error}"


def remote_words(name: str, data: dict) -> str:
    """Отказ службы хоста запуску обновления (имя отказа и его данные) — теми же
    словами, что отказ тела при установке."""
    return _words(_WHAT["apply"], RemoteError(name, dict(data)))


def arg_words(detail: str) -> str:
    """Аргумент запуска обновления не по договору — теми же словами, что отказ тела."""
    return f"{_WHAT['apply']}: {detail}"


class Refusal(UpdateError):
    """Отказ тела словами для человека (текст исключения); `refused` — тот же
    отказ кодом: кому нужен код (шаг сервера в наборе), берёт его отсюда."""

    def __init__(self, text: str, refused: Refused) -> None:
        super().__init__(text)
        self.refused = refused


def _said(call: Callable[[], T]) -> T:
    try:
        return call()
    except Refused as e:
        raise Refusal(words(e), e) from None


def apply(blob: bytes, *, hold: object = "", sha256: str = "", sig: bytes | str | None = None) -> None:
    """Отдать поставку службе хоста: архив — дескриптором безымянного файла,
    подпись — текстом (`sig`; пусто — у выпуска её нет), `sha256` — то, что
    сверено с выпуском (download_asset), `hold` — шаг набора (id хода или
    команды): прежнее держится до фиксации или отката набора.

    Отказ — `UpdateError` с причиной для человека: установщик не запущен,
    сервис работает на прежней версии."""
    _said(lambda: _body.apply(CORE, blob, hold=hold, sha256=sha256, sig=sig))


def alive() -> None:
    """Новая версия на связи — фиксация обновления по отметке жизни
    (`awg-bot __update_guard --alive`); отказ — `UpdateError`."""
    _said(lambda: _body.alive(CORE))


def commit() -> None:
    """Набор зафиксирован — удержанное прежнее прочь (`awg-bot __update_commit`)."""
    _said(lambda: _body.commit(CORE))


def revert() -> None:
    """Откат набора — прежние код и окружение на место (`awg-bot __update_revert`)."""
    _said(lambda: _body.revert(CORE))


def revert_ready() -> bool:
    """Есть ли на что откатиться (`awg-bot __update_revert --check`); не
    узнать — `UpdateError`: что с этим делать, решает вызывающий."""
    return _said(lambda: _body.revert_ready(CORE))


def prev_sweep() -> PrevData:
    """Уборка снимка данных прежней версии по сроку (`awg-bot
    __prev_data_sweep`): что со снимком теперь — `state` (`none`, `pending`,
    `kept`, `dropped` — убран этим вызовом, `busy`), `version`, `until`.
    Не узнать — `UpdateError`."""
    return _said(lambda: _body.prev_sweep(CORE))


def restart_service() -> None:
    """Перезапустить службу самого агента: приказ ставит в очередь служба
    хоста (`systemctl --no-block restart`), ответ приходит раньше остановки;
    отказ — `UpdateError`."""
    _said(lambda: _body.restart_service(CORE))


def restore(copy: str, release: str = "", version: str = "") -> None:
    """Запустить `awg-bot restore --yes [--release <архив>] <копия>` — его
    ставит временным юнитом служба хоста: файл копии и скачанный выпуск копии
    (`release`; пусто — перехода нет) — в каталоге резервных копий, `version` —
    версия выпуска копии (пусто — не названа). Ответ — когда юнит поставлен;
    итог доложит следующий старт по маркеру.

    Отказ — `UpdateError` с причиной для человека: восстановление не запущено,
    сервис работает как прежде."""
    _said(lambda: _body.restore(CORE, copy, release, version))


__all__ = ["GUEST_REFUSED", "GUEST_RESTORE", "SERVICE_UNIT", "CORE", "Refusal", "Refused", "apply", "alive", "commit", "revert",
           "revert_ready", "prev_sweep", "restart_service", "restore", "arg_words", "remote_words", "sig_text", "words", "_SHA",
           "_SIG_OVERSIZE"]
