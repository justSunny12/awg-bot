"""timing — цифры времени кворума переехали в `awgbot/common/quorum/timing.py`;
здесь — те же объекты под прежним именем.

`DEFAULT_PORT` и `jitter` тесты подменяют на этом модуле: вызывающие прежнего
слоя читают их по этому имени в момент вызова (порт зондов — обвязка файервола
и зонды хоста, разброс пробы — такты голосующего сервера и шлюза), поэтому
подмена доходит, как прежде. Правила в common берут свои имена и подменой здесь
не задеваются — так было и до переезда (`candidate` брал `jitter` при импорте)."""
from __future__ import annotations

from awgbot.common.quorum.timing import DEFAULT_PORT, Timing, jitter

__all__ = ["DEFAULT_PORT", "Timing", "jitter"]
