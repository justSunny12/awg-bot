"""doc.py — разделы документа, ключи env, сборка и разбор документа и ответа
переехали в `awgbot/common/gwchan/gwcfg/doc.py` (формат обязан совпадать на
обоих концах канала, а новым частям `domain` недоступен). Здесь — прежнее имя
для импортов прежнего процесса и тестов: те же объекты, не копии; уйдёт вместе
с `domain/`."""
from __future__ import annotations

from awgbot.common.gwchan.gwcfg.doc import (CAP, ENV_KEYS, ENV_REQUIRED, HUMAN, LINK_CONTRACT, MAIL_KEYS, SECTIONS,
                                            CfgError, ack_build, ack_parse, build, human, parse)
from awgbot.common.gwchan.gwcfg.doc import _HEX_RE, _MAX_CONF, _MAX_STR, _hex, _int, _s  # noqa: F401

__all__ = ["CAP", "ENV_KEYS", "ENV_REQUIRED", "HUMAN", "LINK_CONTRACT", "MAIL_KEYS", "SECTIONS", "CfgError",
           "ack_build", "ack_parse", "build", "human", "parse"]
