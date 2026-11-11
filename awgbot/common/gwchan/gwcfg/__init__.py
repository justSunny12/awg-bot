"""
gwcfg/ — документ конфигурации шлюза, который ездит каналом ВПС ↔ шлюз (части:
doc — разделы, ключи env (те же имена, что в юните), сборка и
разбор документа и ответа; check — проверки значений по разделам, конфиги —
через common/wgconf; prints — канонический текст разделов, отпечатки, поколение).

Общий модуль обеих ролей, как gwservices и gwownlists: формат и проверки
обязаны совпадать на концах. Чистые функции — ни одного вызова на хосте.

Сервер — источник желаемого, шлюз — источник фактов: сервер каждый раз
вычисляет документ из тех же источников, из которых собирается файл первого
применения, шлюз отвечает отпечатками того, что у него стоит (снимок), и
доставка идёт по расхождению. Данные — не код: каждое значение проверяется
строго, конфиги WireGuard — белым списком; не прошло одно — отвергается весь
документ.

Проверки аплинка, линка к резерву, кворума, смены ключей линка и документа
целиком (`check_uplink`, `check_reserve`, `check_quorum`, `check_link_rekey`,
`check_doc`) — в `awgbot/domain/gwcfg/check.py`: им нужен вывод открытого ключа
сторонней криптобиблиотекой и блок зондов из util.
"""
from __future__ import annotations

from .doc import (SECTIONS, ENV_KEYS, ENV_REQUIRED, MAIL_KEYS, HUMAN, CAP, LINK_CONTRACT,
                  human, build, parse, ack_build, ack_parse, CfgError)
from .check import (check_env, check_mail, check_token, check_server, check_link,
                    merge_link_keys, join_link_env)
from .prints import (env_text, mail_text, section_print, doc_print, env_print, mail_print,
                     server_print, token_print, link_print,
                     uplink_print, key_fp, PRINT_LEN, reserve_print, quorum_print)

__all__ = [
    "SECTIONS", "ENV_KEYS", "ENV_REQUIRED", "MAIL_KEYS", "HUMAN", "CAP", "LINK_CONTRACT",
    "human", "build", "parse", "ack_build", "ack_parse", "CfgError",
    "check_env", "check_mail", "check_token", "check_server", "check_link",
    "merge_link_keys", "join_link_env",
    "env_text", "mail_text", "section_print", "doc_print", "env_print", "mail_print",
    "server_print", "token_print", "link_print",
    "uplink_print", "key_fp", "PRINT_LEN", "reserve_print", "quorum_print",
]
