"""_common.py — общее у частей своей установки: ключи состояния, журнал, замок
выбора, память процесса и объекты, которые прежний слой отдаёт под прежними
именами (те же объекты, а не копии)."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Final

from awgbot.agent.updates.github.release import UpdateError, version_at_least
from awgbot.agent.updates.model import Blocked

log = logging.getLogger("awgbot.selfupdate")

# ── ключи состояния (прежние имена и значения) ───────────────────────────────
REPORTS_KEY: Final = "update_report_msgs"
MUTE_KEY: Final = "updates_muted"
NOTIFIED_KEY: Final = "update_notified_tag"
AVAILABLE_KEY: Final = "update_available_tag"
RELEASES_KEY: Final = "update_releases"
META_KEY: Final = "update_meta"
CHECKED_KEY: Final = "update_checked_at"
PENDING_KEY: Final = "update_pending"
RESTART_WAIT_KEY: Final = "restart_wait"
CHECK_INTERVAL_S: Final = {"day": 86400, "week": 7 * 86400, "month": 28 * 86400}
SCHEDULE_KEY: Final = "updates.poll_schedule"
REPORTS_MAX: Final = 20

# Тело релиза в сохранённом списке — не длиннее: машинные строки стоят в его
# начале, а уведомлению больше лимита Telegram и не нужно.
BODY_MAX: Final = 4096

# Замок выбора — на процесс: сервисный объект у роли один, а потоки — свои у
# планировщика, канала и кнопок. Повторный вход — из пересчёта в отметку
# уведомления.
LOCK: Final = threading.RLock()

SERVER_OLD: Final = "old"          # сервер прислал `role` без версии — старше 3.3.0


class _DefaultNote:
    """Ответ update_applied_note роли: «своего текста нет — обычный итог»."""

    def __repr__(self) -> str:
        return "DEFAULT_NOTE"


DEFAULT_NOTE: Final = _DefaultNote()


class BlockedError(UpdateError):
    """Ступень отказана: идёт переезд профилей, а выпуск несёт ядро другого
    поколения — код и данные (`blocked`). Текст исключения — слова, если их
    дал прежний слой (`text`), иначе код."""

    def __init__(self, blocked: Blocked, text: str = "") -> None:
        super().__init__(text or blocked.why)
        self.blocked: Final = blocked


@dataclass(frozen=True)
class UpdatePeer:
    """Другая сторона для условия обновления."""
    slot: int               # слот шлюза; 0 — сервер AWG (у агента)
    name: str               # имя шлюза без подписи; у агента пусто
    version: str            # «3.3.0»; "" — неизвестна; SERVER_OLD — сервер старше 3.3.0
    fresh: bool             # держит условие (участник хода; у агента — сервер всегда)
    seen: str = ""          # ISO последней связи

    def meets(self, need: tuple[int, ...]) -> bool:
        return version_at_least(self.version, need)


@dataclass
class Live:
    """Память процесса одного экземпляра прежнего слоя. `tl` — итог последнего
    выбора цели в потоке вызова: решал ли выбор под замком (тег записан там),
    был ли сбой сети и кэш метаданных этого похода — признак потоку, а не
    экземпляру: кнопка и плановая проверка в разных потоках не путают чужой
    сбой со своим."""
    tl: threading.local = field(default_factory=threading.local)


@dataclass(frozen=True)
class Confirmed:
    """Итог своего обновления после перезапуска: на какой тег шли (`pending`),
    встал ли процесс на него (`ok`), что ответила роль (`note`: `DEFAULT_NOTE` —
    обычный итог; иное — её собственный, `None` — молчать) и список изменений
    установленного (только для обычного итога при `ok`; пусто — GitHub не
    ответил)."""
    pending: str
    ok: bool
    note: object
    changes: str
