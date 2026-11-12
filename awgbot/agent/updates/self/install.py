"""install.py — установка выпуска и её служебные команды через службу хоста.

Установщик останавливает и заменяет сам сервис, поэтому идёт временным юнитом
вне его группы процессов. Запускает его служба хоста (`update.*`): агент
приносит архив дескриптором и подпись текстом, а принимать ли архив, решает
она — по ключам подписи установленной поставки. Процессов у агента нет.

Отказ — `Refused` с кодом и тем, что звали; слова для человека из него строит
прежний слой. Гостевой экземпляр обновлением и службой хоста не управляет и
службу хоста не зовёт — `Refused("guest")` до обращения.
"""
from __future__ import annotations

import logging
import re
import tempfile
from typing import TYPE_CHECKING, Callable, Final, Literal, TypeVar

from awgbot.core.update.model import SIG_MAX, PrevData
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Fd

if TYPE_CHECKING:                     # прежний путь установки импортирует только тело — без портов модуля
    from awgbot.agent.updates.self._ports import Core

T = TypeVar("T")
log = logging.getLogger("awgbot.updates")

SERVICE_UNIT: Final = "awg-bot.service"         # служба самого агента в реестре юнитов службы хоста
# Файл подписи длиннее предела подписью быть не может, а в вызов он не помещается. Решает всё
# равно служба хоста: ей уходит заведомо негодный текст — при ключах в поставке она откажет
# «файл подписи не по форме», без ключей подпись не читается вовсе.
_SIG_OVERSIZE: Final = "?"
_SHA: Final = re.compile(r"[0-9a-f]{64}")

# что звали — для слов отказа
What = Literal["apply", "alive", "commit", "revert", "revert_ready", "prev_sweep", "restart", "restore"]
Why = Literal["guest", "no_sha", "write", "remote", "arg"]


class Refused(Exception):
    """Установка или её команда не исполнена. `why`: `guest` — гостевой
    экземпляр; `no_sha` — у поставки нет sha256, сверенного с выпуском;
    `write` — поставка не записана во временный файл (`error` — ошибка ОС);
    `remote` — служба хоста отказала (`error` — её отказ); `arg` — аргумент не
    по договору (`error`). `what` — что звали."""

    def __init__(self, why: Why, what: What | None = None, error: Exception | None = None) -> None:
        super().__init__(why)
        self.why: Final = why
        self.what: Final = what
        self.error: Final = error


def _core(what: What, call: Callable[[], T]) -> T:
    """Вызов службы хоста; отказ — `Refused`. Ветка гостя — у вызывающих, до обращения."""
    try:
        return call()
    except RemoteError as e:
        raise Refused("remote", what, e) from None
    except ValueError as e:                              # аргумент не по договору — до соединения
        raise Refused("arg", what, e) from None


def sig_text(sig: bytes | str | None) -> str:
    """Файл подписи — текстом для вызова: байты как есть (не ASCII — знаком
    замены: служба хоста такой не примет), длиннее предела — заведомо негодный."""
    if not sig:
        return ""
    text = sig if isinstance(sig, str) else bytes(sig).decode("ascii", "replace")
    return text if len(text) <= SIG_MAX else _SIG_OVERSIZE


def apply(core: Core, blob: bytes, *, hold: object = "", sha256: str = "", sig: bytes | str | None = None) -> None:
    """Отдать поставку службе хоста: архив — дескриптором безымянного файла,
    подпись — текстом (`sig`; пусто — у выпуска её нет), `sha256` — то, что
    сверено с выпуском, `hold` — шаг набора (id хода или команды): прежнее
    держится до фиксации или отката набора.

    Служба хоста проверяет архив и запускает `awg-bot update` временным юнитом
    вне группы процессов сервиса — установщик переживает его остановку. stdin
    установщика пуст: вопрос про очистку данных получит «нет».

    Отказ — `Refused`: установщик не запущен, сервис работает на прежней версии."""
    if core.guest():
        raise Refused("guest")
    if _SHA.fullmatch(sha256 or "") is None:
        raise Refused("no_sha")
    step = hold if isinstance(hold, str) else ("1" if hold else "")
    try:
        with tempfile.TemporaryFile(prefix="awg-bot-update-") as f:
            f.write(blob)
            f.flush()
            got = _core("apply", lambda: core.update().apply(Fd(f.fileno()), sig_text(sig), step, sha256))
    except OSError as e:
        raise Refused("write", error=e) from None
    if not got.signed:
        log.warning("обновление: v%s принят службой хоста без подписи — в установленной поставке нет ключей",
                    got.version)


def alive(core: Core) -> None:
    """Новая версия на связи — фиксация обновления по отметке жизни
    (`awg-bot __update_guard --alive`)."""
    if core.guest():
        raise Refused("guest")
    _core("alive", lambda: core.update().alive())


def commit(core: Core) -> None:
    """Набор зафиксирован — удержанное прежнее прочь (`awg-bot __update_commit`)."""
    if core.guest():
        raise Refused("guest")
    _core("commit", lambda: core.update().commit())


def revert(core: Core) -> None:
    """Откат набора — прежние код и окружение на место (`awg-bot __update_revert`)."""
    if core.guest():
        raise Refused("guest")
    _core("revert", lambda: core.update().revert())


def revert_ready(core: Core) -> bool:
    """Есть ли на что откатиться (`awg-bot __update_revert --check`); не
    узнать — `Refused`: что с этим делать, решает вызывающий."""
    if core.guest():
        raise Refused("guest")
    return bool(_core("revert_ready", lambda: core.update().revert_ready()))


def prev_sweep(core: Core) -> PrevData:
    """Уборка снимка данных прежней версии по сроку (`awg-bot
    __prev_data_sweep`): что со снимком теперь — `state` (`none`, `pending`,
    `kept`, `dropped` — убран этим вызовом, `busy`), `version`, `until`."""
    if core.guest():
        raise Refused("guest")
    return _core("prev_sweep", lambda: core.update().prev_sweep())


def restart_service(core: Core) -> None:
    """Перезапустить службу самого агента: приказ ставит в очередь служба
    хоста (`systemctl --no-block restart`), ответ приходит раньше остановки."""
    if core.guest():
        raise Refused("guest")
    _core("restart", lambda: core.unit().restart(SERVICE_UNIT))


def restore(core: Core, copy: str, release: str = "", version: str = "") -> None:
    """Запустить восстановление из резервной копии: `awg-bot restore --yes`
    временным юнитом ставит служба хоста — программу и аргументы составляет
    она, агент называет файл копии, скачанный выпуск копии (`release`, пусто —
    перехода нет) и его версию. Ответ — когда юнит поставлен; итог читает
    следующий старт по маркерам."""
    if core.guest():
        raise Refused("guest", "restore")
    _core("restore", lambda: core.update().restore(copy, release, version))
