"""terms.py — кнопки, общие экранам шлюзов: данные нажатия по шлюзу, двери между экранами, шаги пути, виды экранов.

Действие в данных кнопки и вид в реестре экранов — разные имена: кнопка открывает экран своим обработчиком, а вид зовут
те, кто возвращается на экран без нажатия (ввод, отмена, исход действия). Соседний экран называют здешней функцией: его
модуль клавиатур не берут.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.settings.terms import GATEWAYS, OFF, ON, WANTED
from awgbot.bot.keyboards.settings.terms import kind as section_kind
from awgbot.bot.middleware import ADMIN
from awgbot.render.gateways import terms as words
from awgbot.render.textfmt.fit import Step

# разделы в данных кнопок (`SetCB.sec`): корень, параметры доступа, кому он разрешён
ROOT: Final = GATEWAYS
PARAMS: Final = "rt_params"
USERS: Final = "rt_users"
KEYS: Final = "lk"                         # «🔑 Ключи линка» (прежнее имя); кнопка входа — у «🔧 Сервиса»
RECALL: Final = "recall"                   # отозвать смену ключей, которая ждёт шлюз: `do(KEYS, RECALL, слот)`

# экраны шлюза: действие кнопки (`GwSlotCB.action`)
CARD: Final = "card"
SETUP: Final = "edit"
HEALTH: Final = "health"
SSH: Final = "ssh"
SSH_INSIDE: Final = "ssh_from"             # подсети, которым SSH шлюза открыт мимо фильтра
VPN: Final = "vpn"
ROUTER: Final = "router"
ROUTER_ON: Final = "router_on"             # те же команды сразу после включения режима: с «Отменой»
ROUTER_NET: Final = "router_net"           # и когда вместе с режимом записана подсеть: «Отмена» убирает и её
NETS: Final = "nets"                       # адреса подсетей в туннеле списком
DRIFT: Final = "drift"
PEERS: Final = "peers"                     # связь подсетей всех шлюзов; слота нет
SWITCH_ASK: Final = "switch_ask"
# действия и вопросы, кнопки которых стоят на чужих экранах; прежние имена — у кнопок сообщений до обновления
JOIN: Final = "join"                       # выбор устройства: слот 0 — новый шлюз, иначе замена его устройства
REPAIR: Final = "repair"                   # вопрос «Восстановить?»; `val` — экран, куда вернуться (`CARD`, `HEALTH`)
TRANSIT_ASK: Final = "lan_ask"             # включить или выключить VPN за шлюзом; `val` — чего хотят: `ON`, `OFF`
TUNNEL: Final = "tunnel"                   # адреса в туннеле, какими их знает шлюз
# поля ввода (`bot/gateways/entry.py`): имя — действие кнопки
IN_NAME: Final = "name"
IN_LABEL: Final = "label"
IN_NETS: Final = "lan_nets"
IN_LAN: Final = "lan_other"                 # подсеть для VPN за шлюзом: из его вопроса
IN_PORT: Final = "port"
IN_ADDRESS: Final = "address"
IN_TUNNEL: Final = "own_vpn"               # свои домены: в туннель
IN_DIRECT: Final = "own_ru"                # и напрямую
# откуда спросили о переводе трафика (`val`): из списка шлюзов и с главной; иначе — с карточки
FROM_LIST: Final = "l"
PROVISION: Final = "provision"             # «🚀 Развернуть» корня: `do(ROOT, PROVISION)`
PATH: Final = "path"                       # «🔎 Проверить путь» корня: `do(ROOT, PATH)`

# виды реестра экранов; параметр — слот
LIST_KIND: Final = section_kind(ROOT)      # слота нет
CARD_KIND: Final = "gw"                    # на него же ведут ссылки сообщений
SETUP_KIND: Final = "gw_setup"
HEALTH_KIND: Final = "gw_health"
SSH_KIND: Final = "gw_ssh"
SSH_INSIDE_KIND: Final = "gw_ssh_from"
VPN_KIND: Final = "gw_vpn"
PEERS_KIND: Final = "gw_peers"             # слота нет; тем же видом ссылку `list-peernets` открывает `bot/links.py`
NETS_KIND: Final = "gw_nets"               # им же — ссылки `list-gwnets-N`, `list-gwpeers-N` (`bot/links.py`)
DRIFT_KIND: Final = "gw_drift"             # им же — ссылка `list-drift-N` уведомления о расхождении
TUNNEL_KIND: Final = "gw_tunnel"           # адреса в туннеле; им же названо листание их страниц


def at(action: str, slot: int, val: str = "") -> GwSlotCB:
    """Данные кнопки по шлюзу."""
    return GwSlotCB(action=action, slot=slot, val=val)


def word(label: str, action: str, slot: int, val: str = "") -> str:
    """Слово-кнопка в таблице; `label` — простой текст."""
    return ui.word(label, at(action, slot, val))


def root() -> SetCB:
    return SetCB(sec=ROOT)


def do(sec: str, key: str, val: str = "") -> SetCB:
    """Своё действие раздела доступа (`ROOT`, `PARAMS`, `USERS`)."""
    return SetCB(sec=sec, act="do", key=key, val=val)


def path(gateways: bool = True) -> tuple[Step, ...]:
    """Путь до экранов под «Шлюзами». Вкладки «🛰» нет — их корень стоит под «Настройками», как и в панели."""
    if gateways:
        return steps(ADMIN, "gateways")
    return *steps(ADMIN, "settings"), Step(words.HERE, root().pack())


def path_of(slot: int, name: str, *above: tuple[str, str]) -> tuple[Step, ...]:
    """Путь до экрана шлюза: «Шлюзы», сам шлюз (`name` — простой текст) и экраны над нынешним — (действие, подпись).
    Шлюз — предмет пути: в длинном сворачиваются меню вокруг него, а не он; подпись места туда не ставят — с ней путь не
    встаёт в строку и тогда."""
    return *path(), Step(name, at(CARD, slot).pack(), True), *(Step(label, at(action, slot).pack()) for action, label in above)


__all__ = ["CARD", "CARD_KIND", "DRIFT", "DRIFT_KIND", "FROM_LIST", "HEALTH", "HEALTH_KIND", "IN_ADDRESS", "IN_DIRECT",
           "IN_LABEL", "IN_NAME", "IN_NETS", "IN_PORT", "IN_TUNNEL", "JOIN", "KEYS", "LIST_KIND", "NETS",
           "NETS_KIND", "OFF", "ON", "PARAMS", "PATH", "PEERS", "PEERS_KIND", "PROVISION", "RECALL", "REPAIR", "ROOT",
           "ROUTER", "ROUTER_NET", "ROUTER_ON", "SETUP", "SETUP_KIND", "SSH", "SSH_INSIDE", "SSH_INSIDE_KIND", "SSH_KIND",
           "SWITCH_ASK", "TRANSIT_ASK", "TUNNEL", "TUNNEL_KIND", "USERS", "VPN", "VPN_KIND", "WANTED", "at", "do",
           "path", "path_of", "root", "word"]
