"""prints.py — канонический текст разделов и отпечатки документа переехали в
`awgbot/common/gwchan/gwcfg/prints.py` (отпечатки обязаны совпадать на обоих
концах канала, а новым частям `domain` недоступен). Здесь — прежнее имя для
импортов прежнего процесса и тестов: те же объекты, не копии; уйдёт вместе с
`domain/`."""
from __future__ import annotations

from awgbot.common.gwchan.gwcfg.prints import (PRINT_LEN, doc_print, env_print, env_text, key_fp, link_print,
                                               mail_print, mail_text, quorum_print, reserve_print, section_print,
                                               server_print, token_print, uplink_print)
from awgbot.common.gwchan.gwcfg.prints import _DOMAIN  # noqa: F401

__all__ = ["PRINT_LEN", "doc_print", "env_print", "env_text", "key_fp", "link_print", "mail_print", "mail_text",
           "quorum_print", "reserve_print", "section_print", "server_print", "token_print", "uplink_print"]
