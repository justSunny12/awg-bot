"""
tools/host_word.py — проверка ответа установщика на вопрос об адресе сервера для пользователей.

Проверка — та же, что у настройки `app.network.server_host` (`awgbot.agent.configs.hosts`): значение уходит в
каждую ссылку, а адрес, который установщик принял, а бот отверг бы, человек увидел бы только при импорте
конфигурации — без единого слова об ошибке. Имя не резолвится: DNS может ещё не смотреть на этот хост, а
конфигурации по имени нужны с первой минуты.

Запуск:  python -m tools.host_word СЛОВО
Коды: 0 — по форме (значение — в stdout), 1 — не по форме (причина словами — в stdout), 2 — вызов не по форме.
"""
from __future__ import annotations

import ipaddress
import sys
from typing import Final

from awgbot.agent.configs.hosts import server_host_check
from awgbot.agent.configs.model import SERVER_HOST
from awgbot.agent.settings.model import EMPTY, HOST, IP_TYPO
from awgbot.proto.errors import ApiError

USAGE: Final = "usage: python -m tools.host_word СЛОВО"
WHY: Final = {
    EMPTY: "адрес не введён",
    IP_TYPO: "цифры и точки, но это не IP-адрес",
    HOST: "это не IP-адрес и не доменное имя",
}
IPV6_WORDS: Final = "IPv6 не принимается — нужен IPv4-адрес или доменное имя"


def check(word: str) -> tuple[bool, str]:
    """(по форме, значение или причина словами)."""
    # Настройку держит ещё и предел длины объявления: имя сверх него проходит проверку формы, а сверка файла
    # его отвергает — конфигурации остались бы без адреса. Порядок — как у разбора настройки: длина, потом форма
    limit = SERVER_HOST.limits.max
    if limit is not None and len(word) > limit:
        return False, f"адрес длиннее {limit} знаков"
    try:
        return True, str(server_host_check(word))
    except ApiError as e:
        why = str(e.data.get("why", ""))
        # Отказ IPv6 настройка называет общим «не IP и не имя» — человеку, который ввёл верный адрес IPv6,
        # такая причина ничего не объясняет
        if why == HOST and _is_v6(word):
            return False, IPV6_WORDS
        return False, WHY.get(why, why or e.name)


def _is_v6(word: str) -> bool:
    try:
        return ipaddress.ip_address(word).version == 6
    except ValueError:
        return False


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(USAGE, file=sys.stderr)
        return 2
    good, said = check(argv[0])
    print(said)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
