"""model.py — типы договора модуля dns: записи резолвера администратора."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import Addr4, Max, Port

SERVICES = 64                            # записей сервисов в файле резолвера администратора
NETS = 64                                # подсетей, по обратным зонам которых ищут домены обзора
DIGEST = 16                              # знаков отпечатка источника записей
QNAME = 253                              # знаков в имени запроса к своему резолверу
ANSWERS = 256                            # строк ответа своего резолвера за один вопрос
ANSWER = 512                             # знаков в строке ответа (TXT — в кавычках, как печатает программа)
MDNS_OUT = 64 << 10                      # знаков вывода обзора mDNS
Qtype = Literal["A", "PTR", "TXT", "SRV"]            # виды записей, которые спрашивают у своего резолвера
Qclass = Literal["IN", "CH"]                         # CH — служебные записи самого резолвера (`servers.bind`)
MdnsService = Literal["_smb._tcp"]                   # что ищут обзором mDNS в локальной сети
# режимы скрипта резолвера пользователей: override юнита; слушать ещё адрес; поставить с адресом; снять адрес
ResolverMode = Literal["dropin", "add", "install", "remove"]


@dataclass(frozen=True)
class SmbService:
    """Сервис SMB соседней сети: имя (как объявлено), метка хоста (строчная), адрес, порт."""
    name: Annotated[str, Max(63)]
    host: Annotated[str, Max(63)]
    addr: Addr4
    port: Port
