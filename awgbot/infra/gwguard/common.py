"""common.py — константы, ошибка, подпись ошибок ОС."""
from __future__ import annotations

import re

TABLE_FAMILY = "inet"
TABLE_NAME = "awg_gw_guard"
TABLE = f"{TABLE_FAMILY} {TABLE_NAME}"
FW_ENV = "/etc/awg-gw/firewall.env"
CHAINS = ("input", "tunnel_in", "forward", "postrouting", "output")


class GwGuardError(RuntimeError):
    """Отказ обвязки шлюза словами. `later` — отказ временный (core занят или
    недоступен): действие не исполнено и исход известен — повторить позже.
    `code`, `why` — имя и причина отказа core, если отказал он (иначе пусто)."""
    later = False
    code = ""
    why = ""


class GwGuardLater(GwGuardError):
    later = True


BUSY = "busy"            # занято: замок обвязки или сама служба хоста — ничего не исполнено
TIMEOUT = "timeout"      # вызов не уложился в срок: шаг ещё идёт, исход неизвестен
REFUSED = "refused"      # иной отказ службы хоста или фасада (форма, гость, файл не прочитан)


class Ran(tuple[bool, str]):
    """Итог шага обвязки: прежняя пара `(ok, вывод)` и коды исхода полями — по ним,
    а не по словам вывода, решают вызывающие. `how` — слово строки-итога скрипта
    (`link: …`, `uplink: …` — его отдаёт служба хоста); `why` — почему шаг не
    исполнен, когда отказал не скрипт: `BUSY`, `TIMEOUT`, `REFUSED`; скрипт
    ответил сам (успехом или отказом) — пусто. Пара остаётся парой: распаковка и
    сравнение с `(ok, вывод)` — как прежде."""
    how: str
    why: str

    def __new__(cls, ok: bool, out: str, *, how: str = "", why: str = "") -> "Ran":
        self = super().__new__(cls, (ok, out))
        self.how, self.why = how, why
        return self


def refused_ran(e: Exception) -> Ran:
    """Отказ фасада парой: код причины — из имени отказа службы хоста (`code`), а не из текста."""
    code = getattr(e, "code", "")
    return Ran(False, str(e), why=code if code in (BUSY, TIMEOUT) else REFUSED)


LOCK_BUSY = ("script", "ours")       # причины `busy` о замке обвязки: скрипт юнита или своя транзакция аплинка


def core_refused(what: str, e, detail: str = "") -> GwGuardError:
    """Отказ core — ошибкой пакета с его именем и причиной (`code`, `why`): по ним,
    а не по словам текста, вызывающие разбирают отказ. «Обвязка занята» — только
    о замке обвязки (`LOCK_BUSY`); прочее `busy` (соединения, исполнитель) — «служба
    хоста занята». Временный отказ (`later`) — любое `busy` и core, до которого
    вызов не дошёл. Ошибка записи — словами `_OS_ERRORS`. `detail` — подробности фасада."""
    from awgbot.infra import corewords
    why = str(e.data.get("why") or "")
    if e.name == "busy" and why in LOCK_BUSY:
        err: GwGuardError = GwGuardLater(f"обвязка занята другим прогоном ({why})")
    else:
        said = _OS_ERRORS.get(corewords.os_word(e))
        text = corewords.refusal(what, e) + (f" — {said}" if said else "") + detail
        later = e.name == "busy" or (e.name == "unavailable" and why in ("absent", "connect", "unsent"))
        err = (GwGuardLater if later else GwGuardError)(text)
    err.code, err.why = e.name, why
    return err


# ── локальное состояние: /etc/awg-gw/firewall.env ───────────────────────────
ENV_KEYS = ("ADMIN_IPS_EXTRA", "SSH_PORT", "SSH_FILTER", "SSH_ALLOW", "SSH_ALLOW_RESOLVED")
_ENV_HEAD = ("# awg-bot (шлюз): локальное состояние файервола. Правится из чата агента и\n"
             "# командами awg-bot firewall / awg-bot ssh; читают юнит awg-link-gw и скрипт\n"
             "# обвязки. ADMIN_IPS_EXTRA — доверенные из туннеля сверх бандла; SSH_PORT —\n"
             "# порт, который слушает sshd (факт, пишет агент); SSH_FILTER/SSH_ALLOW/\n"
             "# SSH_ALLOW_RESOLVED — фильтр SSH снаружи и его адреса.\n")
_ENV_LINE_RE = re.compile(r'^([A-Z_][A-Z0-9_]*)="([^"\n]*)"$', re.M)
_HOST_RE = re.compile(r"[A-Za-z0-9.-]{1,253}")
_ADDR_CHARS_RE = re.compile(r"[0-9A-Fa-f:./]+")     # ipaddress пускает scope id (%…) — sh нет


TIMEOUT_MARK = "не отработал за"      # слова человеку о сроке; срок узнают по коду (`Ran.why`), не по ним


# ── шлюзовое устройство: аплинк этой машины и решение скрипта ────────────────
STATUS_FILE = "/etc/awg-gw/gateway.status"


# ── политика «Telegram → аплинк»: ip rule по метке + маршрут в таблице ──────
# Ставит PostUp аплинка при подъёме; systemd-networkd при своём (пере)запуске
# по умолчанию сносит ЧУЖИЕ ip rule и маршруты — интерфейс жив, метка стоит,
# а пакеты Telegram уходят провайдеру локальной сети. Агент проверяет каждый тик и
# перевыставляет сам: это два idempotent-вызова ip, юнит дёргать незачем.

UPLINK_TABLE = 100
TG_MARK = 1


# ── локальная сеть без VPN ──────────────────
LAN_TABLE_NAME = "awg_lan"
DNSMASQ_D = "/etc/dnsmasq.d"
LAN_STATUS_FILE = "/var/lib/awg-gw/lists.status"
LAN_LISTS_SCRIPT = "/usr/local/sbin/awg-lan-lists.sh"
LAN_DOMAIN_SCRIPT = "/usr/local/sbin/awg-lan-domain.sh"
OWN_LIST_FILES = ("awg-gw-vpn-user.conf", "awg-gw-ru-user.conf")   # свои списки в conf-dir
# Сроки помощников — те же, что держит служба хоста (она их и запускает): по ним агент
# считает предел опроса задания и называет срок человеку. Входные файлы помощников
# (полный список для `sync`, домены для `fill`, записи соседей) пишет служба хоста.
LAN_LISTS_TIMEOUT = 600                           # фиды: скачивание, проверка, рестарт резолвера
OWN_FILL_TIMEOUT = 1800                           # dig по каждому домену, до 500 доменов — фоном
# скрипты своих списков и записей SMB ждут блокировку lists.lock до 60 с: срок
# длиннее на рабочий шаг (dig исключений, --test, рестарт), иначе отказ «занято» не доходил
# бы, а в панель шёл бы «timed out»; снятие между записью файлов и рестартом оставило бы
# новые файлы без рестарта демона
LAN_SCRIPT_TIMEOUT = 150


LAN_FEED_DIR = "/var/lib/awg-gw/feed"


# ── сервисы соседних сетей ─────────────────
LAN_SERVICES_SCRIPT = "/usr/local/sbin/awg-lan-services.sh"
GW_ETC = "/etc/awg-gw"                                      # link.prev / link.next — точки отката документа
PEER_SERVICES_CONF_NAME = "awg-gw-peer-services.conf"   # файл в /etc/dnsmasq.d на получателе
PEER_SERVICES_CONF = f"{DNSMASQ_D}/{PEER_SERVICES_CONF_NAME}"


_OS_ERRORS = {
    "ENOSPC": "нет места на диске", "EROFS": "диск только для чтения", "EACCES": "нет прав на запись",
    "EPERM": "нет прав на запись", "ENOENT": "директория не найдена", "EIO": "ошибка ввода-вывода диска",
    "EDQUOT": "исчерпана дисковая квота", "ENOTDIR": "директория не найдена",
    "EEXIST": "директория не найдена",    # на месте каталога — файл
}


def os_error_text(e: OSError) -> str:
    """Ошибка записи файла — человеческой строкой вместо «[Errno 28] No space
    left on device: '/var/lib/…'»: причина по коду, остальное человеку ни к чему."""
    import errno
    name = errno.errorcode.get(e.errno or 0, "")
    return _OS_ERRORS.get(name) or (f"ошибка записи ({name})" if name else "ошибка записи")
