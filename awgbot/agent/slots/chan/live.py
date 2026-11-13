"""live.py — канал конфигурации слотов: журнал, замок своих списков, имена ключей и сроки.

Ключ слота лежит в базе как «<имя>_<слот>» (`key`); имена — те же, что писали
прежние сборки, их держит реестр слотовых ключей. Журнал — тот же, что у
прежнего пакета канала: по его имени строки ищут разбор журналов и тесты.
"""
from __future__ import annotations

import logging
import threading
from typing import Final

log = logging.getLogger("awgbot.domain.services.gwchannel")

# слияние своих списков: два слота — два потока; создание канона — внутри
_OWN_LOCK: Final = threading.RLock()

# Хендшейк линка не старше — шлюз «на связи» (карточка слота, время связи).
GWLINK_FRESH_HANDSHAKE_S: Final = 180

# ── сессия и снимок ──────────────────────────────────────────────────────────
SESSION: Final = "gwlink_session"
SEEN: Final = "gwlink_seen"
SNAP: Final = "gwlink_snap"
SNAP_REV: Final = "gwlink_snap_rev"
SNAP_AT: Final = "gwlink_snap_at"
SNAP_TS: Final = "gwlink_snap_ts"
ERROR: Final = "gwlink_error"
CAPS: Final = "gwlink_caps"
# сколько непрочитанного на шлюзе без бота было в сказанном событии; пусто — не говорили
UNREAD_TOLD: Final = "gwlink_unread_told"
# адрес сервера, по которому до него дошёл шлюз слота: {ip, at, own} — в документ этого слота
SRV_EP: Final = "gwlink_srv_ep"

# ── сервисы соседних сетей ───────────────────────────────────────────────────
SVC: Final = "gwlink_svc"                 # список SMB-серверов сети слота (после чистки)
PEER_SVC: Final = "gwlink_peer_svc"       # ответ слота на раздачу записей соседей
SVC_NEIGHBOUR_STALE_S: Final = 24 * 3600  # сосед молчит дольше — его сервисы не раздаются

# ── свои списки, общие для всех шлюзов ───────────────────────────────────────
OWN: Final = "gwlink_own_lists"           # канон: {"gen", "ver", "items": {домен: [вид, слот, время]}}
OWN_UPTO: Final = "gwlink_own_upto"       # «<run> <n>» — последнее разобранное событие слота
OWN_ACK: Final = "gwlink_own_ack"         # ответ слота на канон: {ok, hash, n, at, error}
OWN_REJ: Final = "gwlink_own_rej"         # что из последнего пакета слота отвергнуто: [[домен, причина]]
OWN_CAP: Final = "gwlink_own_cap"         # «1»/«0» — назвал ли агент own_hash в hello (знает ли синхронизацию)

# ── фиды локальной сети ──────────────────────────────────────────────────────
# Те же источники, что у скрипта списков на шлюзе (awg-lan-lists.sh): сервер и
# так ходит к этому репозиторию за своими списками, а локальный адрес с этим
# перестаёт ходить на GitHub и в Google каждые шесть часов.
LAN_ITDOG: Final = "https://raw.githubusercontent.com/itdoginfo/allow-domains/main"
LAN_DOMAINS_URL: Final = LAN_ITDOG + "/Russia/inside-dnsmasq-ipset.lst"
LAN_SERVICES: Final = ("telegram", "meta", "twitter", "cloudflare", "discord")
LAN_GOOG_URL: Final = "https://www.gstatic.com/ipranges/goog.json"
FEEDS_AT: Final = "gwlink_lan_feeds_at"
# момент последней удачной сверки с источниками — и когда фиды не изменились:
# по нему канал заново подтверждает шлюзам «у тебя актуальные» (deliver_lists)
FEEDS_CHECKED: Final = "gwlink_lan_feeds_checked"
FEEDS_MISS: Final = "gwlink_lan_feeds_miss"     # неполных сборов подряд при прежнем фиде
FEEDS_MISS_MAX: Final = 3                       # столько подряд — публикуем неполный: источник пропал надолго
LISTS: Final = "gwlink_lists"

# ── документ конфигурации ────────────────────────────────────────────────────
CFG_GEN: Final = "gwcfg_gen"
CFG_HASH: Final = "gwcfg_hash"
CFG_ACK: Final = "gwcfg_ack"
CFG_LINK_ERR: Final = "gwcfg_link_err"          # почему желаемый конфиг линка не собран
CFG_UPLINK_ERR: Final = "gwcfg_uplink_err"      # почему раздел uplink не едет: не прошёл проверку агента
CFG_ENV_ERR: Final = "gwcfg_env_err"            # раздел env не прошёл проверку — документа нет вовсе
CFG_UPLINK_TOLD: Final = "gwcfg_uplink_declined_told"
CFG_TOKEN_TOLD: Final = "gwcfg_token_failed_told"
CFG_BACKUP_NUDGED: Final = "gwcfg_backup_q_nudged"
# о каких разделах, ждущих решения на шлюзе без бота, уже сказано: раздел → отпечаток ожидания
CFG_WAIT_TOLD: Final = "gwcfg_wait_told"

# ── порт канала: смена без обрыва ────────────────────────────────────────────
CHPORT_CUR: Final = "gw_chport_cur"
CHPORT_PREV: Final = "gw_chport_prev"           # «порт|когда»: прежний порт слушаем ещё неделю
CHPORT_PREV_DAYS: Final = 7

# ── «SMB в туннеле» и резолвер администратора ────────────────────────────────
SMB_SETTING: Final = "app.routing.smb_tunnel"
SMB_APPLIED: Final = "smb_tunnel_applied"       # отпечаток поставленного файла записей
DNS_ALERT: Final = "admin_dns_alert"            # «резолвер администратора не отвечает» уже сказано
DNS_FAIL: Final = "admin_dns_failed_once"       # прошлый тик резолвер молчал, тревоги ещё не было


def key(name: str, slot: int | str) -> str:
    """Ключ слота в базе: «<имя>_<слот>»."""
    return f"{name}_{int(slot)}"
