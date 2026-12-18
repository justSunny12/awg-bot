"""why.py — часть пакета gateway (см. __init__): причина отказа шлюза словами по коду — одна таблица на оба
бота. Коды — семейства `cfg`, `rekey` и `upd` провода канала, уточнение применения — внутренний код шлюза, который
приходит частью `k` причины; отказ аплинка вне документа — код обвязки.

Слова — размеченный текст: чужие данные из `key` (ключ, подсеть, адрес, версия или линия выпуска) экранируются здесь. Кода в словах нет:
незнакомый код — пусто, и место показа говорит свою общую фразу. Текст системы сюда не входит — его показ
выводит отдельно от слов причины. У `upd` версия цели — в месте показа, `n` при `generation` — поколение выпуска.
"""
from __future__ import annotations

import html
from typing import Callable, Final, Mapping

from awgbot.render.words import HOST_REFUSED, OCCUPIED, ver

Words = Callable[[str, int], str]       # (о чём код, число) → слова разметкой


def _same(words: str) -> Words:
    return lambda key, n: words


def _about(with_key: Callable[[str], str], without: str) -> Words:
    """Слова, в которые входит `key`; `key` нет — слова без него."""
    return lambda key, n: with_key(html.escape(key, quote=False)) if key else without


def _net(with_net: Callable[[str], str], without: str) -> Words:
    """Слова с подсетью или адресом из `key` — моноширинно."""
    return _about(lambda k: with_net(f"<code>{k}</code>"), without)


def _within(with_n: Callable[[int], str], without: str) -> Words:
    """Слова со сроком `n` (секунды); срока нет — слова без него."""
    return lambda key, n: with_n(n) if n > 0 else without


HOST: Final = "служба хоста шлюза отказала"
LINK_DOWN: Final = "линк на новом конфиге не поднялся"
FOREIGN: Final = "на шлюзе посторонний AWG-туннель — он не тронут, аплинк не поставлен"
UNNAMED: Final = "аплинк этого устройства не найден"

# код семейства `cfg` → слова. Проверка формы — фразы, которыми шлюз называл отказ прежде (с именами ключей
# обвязки); то, что прежде было текстом ошибки как есть, — словами без него
CFG: Final[Mapping[str, Words]] = {
    "not_dict": _same("раздел документа не того вида"),
    "missing_key": _about(lambda k: f"в документе нет {k}", "в документе нет обязательного поля"),
    "too_many": _about(lambda k: f"{k}: слишком много значений", "слишком много значений"),
    "client_subnet": _same("CLIENT_SUBNET: нужна частная IPv4-подсеть с префиксом /16–/28"),
    "admin_ips": _same("ADMIN_IPS: только IPv4-адреса, не больше 64"),
    "lan_mode": _same("LAN_MODE: только 0 или 1"),
    "resolver": _same("RESOLVER: не IPv4-адрес"),
    "lan_subnets": _same("LAN_SUBNETS: не подсети IPv4"),
    "peer_net_public": _net(lambda k: f"PEER_LAN_NETS: {k} — не частная IPv4-подсеть",
                            "PEER_LAN_NETS: не частная IPv4-подсеть"),
    "peer_net_host": _net(lambda k: f"PEER_LAN_NETS: {k} — не подсеть", "PEER_LAN_NETS: не подсеть"),
    "peer_net_overlap": _net(lambda k: f"PEER_LAN_NETS: {k} пересекается с другой подсетью",
                             "PEER_LAN_NETS: подсеть пересекается с другой подсетью"),
    "port": _about(lambda k: f"{k}: порт вне 1–65535", "порт вне 1–65535"),
    "mail_login": _same("почта: логин пуст или длиннее 254 символов"),
    "mail_password": _same("почта: пароль пуст"),
    "mail_host": _about(lambda k: f"почта: {k} — недопустимое имя хоста", "почта: недопустимое имя хоста"),
    "server_name": _same("имя сервера: только [A-Za-z0-9._-], до 64 символов"),
    "bot_provider": _same("бот шлюза: поставщик не Telegram"),
    "bot_token": _same("токен: не похоже на токен бота"),
    "extra_key": _same("в разделе документа лишнее поле"),
    "admin_descriptor": _same("аккаунты администратора: описатель не по форме"),
    "admin_bound": _same("аккаунт администратора уже привязан к другому участнику шлюза"),
    "conf_parse": _same("конфиг в документе не разобран"),
    "conf_keys": _same("в конфиге из документа недопустимые строки"),
    "link_address": _same("конфиг линка: Address — не адрес"),
    "link_not_in_cidr": _net(lambda k: f"конфиг линка: Address не в /30 линка {k}",
                             "конфиг линка: Address не в /30 линка"),
    "link_address_changed": _same("конфиг линка: Address другой — адрес линка каналом не меняется"),
    "link_keys_fixed": _same("конфиг линка: ключи, PSK и обфускация меняются только переходом ключей"),
    "link_endpoint": _same("конфиг линка: Endpoint не задан или недопустим"),
    "link_keepalive": _same("конфиг линка: PersistentKeepalive — число или диапазон"),
    "link_allowed_ips": _same("конфиг линка: AllowedIPs не сходятся с настройками документа"),
    "uplink_key": _about(lambda k: f"конфиг аплинка: ключ не сходится ({k})", "конфиг аплинка: ключ не сходится"),
    "uplink_conf": _same("конфиг аплинка: нужен Table = off"),
    "rekey_conf": _same("новые ключи линка не прошли проверку"),
    "section_form": _same("раздел документа не по форме"),
    "watch_value": _about(lambda k: f"настройки наблюдения: {k} — значение не подходит",
                          "настройки наблюдения: значение не подходит"),
    # применение на шлюзе
    "busy": _same("обвязка занята"),
    "write": _same("файл на шлюзе не записан"),
    "link_down": _same(LINK_DOWN),
    "uplink_down": _within(lambda n: f"аплинк не поднялся за {n} с", "аплинк не поднялся"),
    "bot_refused": _same("Telegram не принял новый токен"),
    "unit": _same("обвязка не применилась"),
    "host": _same(HOST),
}

# уточнение применения: внутренний код шлюза (`k` причины) → (код провода, при котором он приходит; слова).
# Уточнение — только при своём коде: `k` других кодов несёт другое (ключ проверки, код обвязки аплинка)
APPLY: Final[Mapping[str, tuple[str, Words]]] = {
    "unit_write": ("unit", _same("обвязка не переписана")),
    "reassert": ("unit", _same("обвязка не применилась")),
    "link_write": ("write", _same("конфиг линка не записан")),
    "store_write": ("write", _same("запись в базу шлюза не прошла")),
    "link_refused": ("link_down", _same("скрипт линка отказал")),
    "no_handshake": ("link_down", _within(lambda n: f"линк не поднялся за {n} с", LINK_DOWN)),
    "link_not_run": ("host", _same("служба хоста шлюза не запустила постановку конфига линка")),
    "still_applying": ("busy", _same("обвязка всё ещё применяет настройки — итог в 🩺 Здоровье через несколько минут")),
    "activating": ("busy", _same("обвязка ещё запускается")),
    "retrying": ("busy", _same("обвязка повторяет прогон после отказа — дождись итога или смотри замечания")),
    "busy": ("busy", _same("обвязка занята")),
    "applying": ("busy", _same("агент применяет другую конфигурацию шлюза")),
    "unit_unread": ("busy", _same("состояние обвязки не прочитано")),
    "join": ("busy", _same("шлюз ещё в сопряжении")),
    "uplink_foreign": ("host", _same(FOREIGN)),
    "uplink_unnamed": ("host", _same(UNNAMED)),
}

# код семейства `rekey` → слова; `unknown` — слов нет (причина не названа)
REKEY: Final[Mapping[str, str]] = {
    "busy": "идёт другая смена ключей",
    "conf": "новые ключи линка не прошли проверку",
    "link_down": "линк на новых ключах не поднялся",
    "host": HOST,
}

# код семейства `upd` → слова без версии цели (её называет место показа)
UPD: Final[Mapping[str, Words]] = {
    "busy": _same(OCCUPIED),
    "rekey": _same("занят: идёт смена ключей линка"),
    "signature": _same("подпись выпуска не сошлась"),
    "fetch": _same("GitHub не ответил"),
    "install": _same("установка не удалась"),
    "host": _same(HOST_REFUSED),
    "version": _same("версия не читается"),
    "older": _about(lambda k: f"старше установленной {ver(k)} — обновление только вперёд",
                    "старше установленной — обновление только вперёд"),
    "line": _about(lambda k: f"другой линии выпусков ({k}), чем сервер AWG",
                   "другой линии выпусков, чем сервер AWG"),
    "not_release": _same("шлюз — сборка не из выпуска"),
    "no_release": _same("выпуска нет на GitHub"),
    "meta": _same("метаданные выпуска не прочитаны"),
    "barrier": _about(lambda k: f"за пропущенным выпуском {ver(k)}", "за пропущенным выпуском"),
    "digest": _same("digest выпуска у GitHub не совпал с названным сервером AWG"),
    "generation": lambda key, n: (f"выпуск несёт AmneziaWG поколения {n} — другого, чем у шлюза"
                                   if n > 0 else "выпуск несёт другое поколение AmneziaWG, чем у шлюза"),
    "no_step": _about(lambda k: f"ступени для шлюза нет — нужен как минимум {ver(k)}", "ступени для шлюза нет"),
    "not_applied": _same("обновление не применилось"),
    "revert": _same("прежняя версия не вернулась"),
    "silent": _same("обновлённый шлюз не вышел на связь за 10 минут"),
    "unknown": _same("причина не распознана"),
}

# код обвязки аплинка → слова; перечень кодов открыт — прочий код говорит, что скрипт отказал
UPLINK: Final[Mapping[str, str]] = {
    "uplink_unnamed": UNNAMED,
    "uplink_foreign": FOREIGN,
    "conf_rejected": "конфиг аплинка не записан",
    "write": "конфиг аплинка не записан",         # журнал транзакции аплинка не записан в базу агента
    "uplink_write": "конфиг аплинка не записан",
    "uplink_backup": "конфиг аплинка не записан",
    "no_handshake": "аплинк не поднялся за 60 с",
}
UPLINK_OTHER: Final = "скрипт обвязки отказал"


def cfg_why(code: str, key: str = "", n: int = 0) -> str:
    """Причина семейства `cfg` словами: уточнение по `key` при своём коде сильнее кода; незнакомое — пусто."""
    found = APPLY.get(key)
    if found is not None and found[0] == code:
        return found[1](key, n)
    words = CFG.get(code)
    return words(key, n) if words is not None else ""


def rekey_why(code: str) -> str:
    """Причина отказа смены ключей линка словами; незнакомое — пусто."""
    return REKEY.get(code, "")


def upd_why(code: str, key: str = "", n: int = 0) -> str:
    """Причина отказа обновления словами; незнакомый код — пусто."""
    words = UPD.get(code)
    return words(key, n) if words is not None else ""


def uplink_why(code: str) -> str:
    """Отказ аплинка вне документа словами по коду обвязки; кода нет — пусто."""
    return UPLINK.get(code, UPLINK_OTHER) if code else ""


__all__ = ["APPLY", "CFG", "FOREIGN", "HOST", "REKEY", "UNNAMED", "UPLINK", "UPLINK_OTHER", "cfg_why", "rekey_why",
           "UPD", "upd_why", "uplink_why"]
