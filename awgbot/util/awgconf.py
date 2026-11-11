"""awgconf — разбор текста конфига AmneziaWG переехал в `awgbot/common/awgconf.py`
(его зовут и модули агента, которым util недоступен). Здесь — прежнее имя для
импортов прежнего процесса и тестов: те же объекты, не копии; уйдёт вместе с
`util/`."""
from __future__ import annotations

from awgbot.common.awgconf import OBFUSCATION_KEYS, extract_param, parse_interface_params, split_conf

__all__ = ["OBFUSCATION_KEYS", "extract_param", "parse_interface_params", "split_conf"]
