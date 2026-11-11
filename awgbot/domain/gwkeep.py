"""gwkeep — закрытый список копии настроек шлюза переехал в
`awgbot/common/gwchan/gwkeep.py` (формат обязан совпадать на обоих концах
канала, а новым частям `domain` недоступен). Здесь — прежнее имя для импортов
прежнего процесса и тестов: те же объекты, не копии; уйдёт вместе с `domain/`."""
from __future__ import annotations

from awgbot.common.gwchan.gwkeep import (CAP, CONF_KEYS, FW_KEYS, GROUPS, MAIL_KEYS, MAX_FW, MAX_STR, V, block,
                                         clean, differs, print_, traffic_clean, traffic_merge)
from awgbot.common.gwchan.gwkeep import _FW_RE, _MONTH_RE, _flat, _value  # noqa: F401

__all__ = ["CAP", "CONF_KEYS", "FW_KEYS", "GROUPS", "MAIL_KEYS", "MAX_FW", "MAX_STR", "V", "block", "clean",
           "differs", "print_", "traffic_clean", "traffic_merge"]
