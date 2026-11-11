"""gwownlists — свои списки, общие для всех шлюзов, переехали в
`awgbot/common/gwchan/gwownlists.py` (формат события и отпечаток канона обязаны
совпадать на концах канала, а новым частям `domain` недоступен). Здесь — прежнее
имя для импортов прежнего процесса и тестов: те же объекты, не копии; уйдёт
вместе с `domain/`."""
from __future__ import annotations

from awgbot.common.gwchan.gwownlists import (DEL, DOMAIN_RE, KINDS, MAX_DOMAIN_LEN, MAX_DOMAINS, MAX_EVENTS,
                                             REJ_KEEP, REJECT_HUMAN, apply_events, canon_items, clean, counts,
                                             diff, digest, merge, norm_domain, parse_list, reject_human,
                                             render_sync, valid_domain)
from awgbot.common.gwchan.gwownlists import _denied  # noqa: F401

__all__ = ["DEL", "DOMAIN_RE", "KINDS", "MAX_DOMAIN_LEN", "MAX_DOMAINS", "MAX_EVENTS", "REJ_KEEP", "REJECT_HUMAN",
           "apply_events", "canon_items", "clean", "counts", "diff", "digest", "merge", "norm_domain", "parse_list",
           "reject_human", "render_sync", "valid_domain"]
