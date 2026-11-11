"""
gwcfg/ — прежнее имя документа конфигурации шлюза: разделы, разбор, проверки и
отпечатки переехали в `awgbot/common/gwchan/gwcfg/` (формат и проверки обязаны
совпадать на концах канала, а новым частям `domain` недоступен). Здесь те же
объекты под прежними именами; на месте — только проверки, которым нужен вывод
открытого ключа сторонней криптобиблиотекой и блок зондов (`check.py`). Уйдёт
вместе с `domain/`.
"""
from __future__ import annotations

from .doc import (SECTIONS, ENV_KEYS, ENV_REQUIRED, MAIL_KEYS, HUMAN, CAP, LINK_CONTRACT,
                  human, build, parse, ack_build, ack_parse, CfgError)
from .check import (check_env, check_mail, check_token, check_server, check_link,
                    check_uplink, check_doc, check_link_rekey, merge_link_keys, join_link_env, check_reserve,
                    check_quorum)
from .prints import (env_text, mail_text, section_print, doc_print, env_print, mail_print,
                     server_print, token_print, link_print,
                     uplink_print, key_fp, PRINT_LEN, reserve_print, quorum_print)

__all__ = [
    "SECTIONS", "ENV_KEYS", "ENV_REQUIRED", "MAIL_KEYS", "HUMAN", "CAP", "LINK_CONTRACT",
    "human", "build", "parse", "ack_build", "ack_parse", "CfgError",
    "check_env", "check_mail", "check_token", "check_server", "check_link",
    "check_uplink", "check_doc", "check_link_rekey", "merge_link_keys", "join_link_env", "check_reserve", "check_quorum",
    "env_text", "mail_text", "section_print", "doc_print", "env_print", "mail_print",
    "server_print", "token_print", "link_print",
    "uplink_print", "key_fp", "PRINT_LEN", "reserve_print", "quorum_print",
]
