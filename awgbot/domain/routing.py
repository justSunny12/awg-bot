"""
routing.py — чистая логика доступа через шлюзы под прежним именем: тела — у
модуля маршрутизации агента (`agent/routing/domains.py`), здесь те же объекты.
"""

from __future__ import annotations

from awgbot.agent.routing.domains import (  # noqa: F401  — прежние имена
    DomainRejected, MAX_DOMAIN_LEN, MAX_LABEL_LEN, is_denied, is_plain, normalize, parse_batch,
    parse_domain_list, plain_domains,
)

__all__ = [
    "DomainRejected", "normalize", "is_denied",
    "parse_batch", "plain_domains", "parse_domain_list", "is_plain",
    "MAX_DOMAIN_LEN", "MAX_LABEL_LEN",
]
