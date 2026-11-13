"""
gwguard/ — сторона ШЛЮЗА (части: common — константы и ошибка; unit — юнит обвязки и
локальное состояние; nft — таблица и наборы; wg — аплинк, политика, маршрут по умолчанию, хендшейк и линк со слов ядра через core;
script — скрипт обвязки под core (конфиг линка, транзакция аплинка, сопряжение); uplinktxn —
пути и итоги транзакции аплинка; lan — локальная сеть и сервисы (помощники `awg-lan-*.sh` — заданиями core); rsv — линк к резерву,
режимы reserve-gw-setup.sh под core, импортируется отдельно): чтение таблицы `inet awg_gw_guard`, которую ставит
routing-gw-setup.sh (юнит awg-link-gw.service), и локальные добавки к ней.

Генератор таблицы — ОДИН, скрипт: он же реассертит её при загрузке и по
`systemctl restart awg-link-gw.service`. Агент таблицу не пишет — только
читает (проверки, панель) и просит перевыставить; единственное исключение —
наборы с динамикой (`ssh_allow4`, `server4`: резолв имён DynDNS; `lan4`: подсеть
локального интерфейса), состав которых агент приводит через `set_sync`
(`fw.gw_set_put` у core), как основной бот держит admin4. Все чтения и правки
хоста на этой стороне — через core: процессов у агента нет.

Юнит обвязки агент правит только по данным канала линка
(`unit_set_env`/`unit_restore`): настройки документа конфигурации
(`gwcfg.ENV_KEYS`) с перезапуском юнита и ключи признания аплинка (`GATEWAY_PUBKEY`,
`GATEWAY_PREV_PUBKEY`) — строками `Environment=` у core (`unit.env_put`), под
замком обвязки, который держит core; при отказе возвращает прежние строки тех же
ключей (текст юнита агенту не отдаётся). Сверх этого — строка `AWG_GW_UNIT_RUN=1` (по ней
прогон юнита после замка сверяет свои строки с диском): юниту прежнего
образца агент дописывает её сам, не дожидаясь полного прогона скрипта. Фиды,
привезённые каналом, лежат в /var/lib/awg-gw/feed и
применяются тем же скриптом списков с AWG_LAN_FROM (его запускает core).

Локальное состояние файервола шлюза — /etc/awg-gw/firewall.env, его читают
скрипт и юнит (EnvironmentFile): ADMIN_IPS_EXTRA (доверенные из туннеля сверх
бандла, `awg-bot firewall allow`), SSH_PORT (факт: порт, который слушает
sshd — пишет агент; запись — у core, `fw.gw_env_put`), SSH_FILTER, SSH_ALLOW, SSH_ALLOW_RESOLVED (SSH снаружи,
раздел «Доступ по SSH» агента и `awg-bot ssh …`).
"""
from __future__ import annotations

from pathlib import Path   # noqa: F401 — тесты подменяют Path через пакет

from awgbot.common import config   # noqa: F401

from .common import BUSY, REFUSED, TIMEOUT, Ran, TABLE_FAMILY, TABLE_NAME, TABLE, FW_ENV, CHAINS, GwGuardError, GwGuardLater, ENV_KEYS, _ENV_HEAD, _ENV_LINE_RE, _HOST_RE, _ADDR_CHARS_RE, TIMEOUT_MARK, STATUS_FILE, UPLINK_TABLE, TG_MARK, LAN_TABLE_NAME, DNSMASQ_D, LAN_STATUS_FILE, LAN_LISTS_SCRIPT, LAN_DOMAIN_SCRIPT, OWN_LIST_FILES, OWN_FILL_TIMEOUT, LAN_SCRIPT_TIMEOUT, LAN_LISTS_TIMEOUT, LAN_FEED_DIR, LAN_SERVICES_SCRIPT, PEER_SERVICES_CONF_NAME, PEER_SERVICES_CONF, _OS_ERRORS, os_error_text, GW_ETC
from .nft import table_info, iptables_forward_policy, set_sync, collapse, overlaps, lan_table_info, forward_accepts
from .unit import read_env, _check_env_value, write_env, read_extra, write_extra, plumbing_installed, lan_nets, _norm_elem, server_host, _unit_cache, unit_text, unit_env_all, unit_env_strict, unit_env_known, unit_admin_ips, unit_state, unit_path, unit_set_env, unit_restore, is_timeout, reassert, unit_env, lan_mode
from .wg import interfaces, _endpoint_host, peer_pubkey, peer_state, set_peer_endpoint, uplink_interface, uplink_pubkey, script_status, default_route, default_route_dev, default_route_via, uplink_policy, uplink_policy_ensure, client_subnet, handshake_age, handshake_state, link_state, link_restart, link_applied_how
from .uplinktxn import APPLY_LOCK_PATH, uplink_applied_how, uplink_conf_path
from .script import link_apply, is_busy, uplink_begin, uplink_finish, uplink_end, join_link, join_finish, conf_lines
from .lan import lists_status, lan_own_lists, dnsmasq_active, upstream_stats, iface_for_subnet, run_lan_lists, avahi_browse_available, avahi_active, avahi_browse, run_lan_services, dns_local, lan_domain_has_sync, run_lan_domain

__all__ = ["BUSY", "REFUSED", "TIMEOUT", "Ran", "is_busy", "join_link", "join_finish", "uplink_begin", "uplink_conf_path", "APPLY_LOCK_PATH", "uplink_finish", "uplink_end", "conf_lines", "GwGuardLater", "unit_env_strict", "unit_env_known", "uplink_applied_how", "handshake_state", "GW_ETC", "handshake_age", "link_apply", "link_applied_how", "TABLE_FAMILY", "TABLE_NAME", "TABLE", "FW_ENV", "CHAINS", "GwGuardError", "ENV_KEYS", "_ENV_HEAD", "_ENV_LINE_RE", "_HOST_RE", "_ADDR_CHARS_RE", "TIMEOUT_MARK", "STATUS_FILE", "UPLINK_TABLE", "TG_MARK", "LAN_TABLE_NAME", "DNSMASQ_D", "LAN_STATUS_FILE", "LAN_LISTS_SCRIPT", "LAN_DOMAIN_SCRIPT", "OWN_LIST_FILES", "OWN_FILL_TIMEOUT", "LAN_SCRIPT_TIMEOUT", "LAN_LISTS_TIMEOUT", "LAN_FEED_DIR", "LAN_SERVICES_SCRIPT", "PEER_SERVICES_CONF_NAME", "PEER_SERVICES_CONF", "_OS_ERRORS", "os_error_text", "table_info", "iptables_forward_policy", "set_sync", "collapse", "overlaps", "lan_table_info", "forward_accepts", "read_env", "_check_env_value", "write_env", "read_extra", "write_extra", "plumbing_installed", "lan_nets", "_norm_elem", "server_host", "_unit_cache", "unit_text", "unit_env_all", "unit_admin_ips", "unit_state", "unit_path", "unit_set_env", "unit_restore", "is_timeout", "reassert", "unit_env", "lan_mode", "interfaces", "_endpoint_host", "peer_pubkey", "peer_state", "set_peer_endpoint", "uplink_interface", "uplink_pubkey", "script_status", "default_route", "default_route_dev", "default_route_via", "uplink_policy", "uplink_policy_ensure", "client_subnet", "link_state", "link_restart", "lists_status", "lan_own_lists", "dnsmasq_active", "upstream_stats", "iface_for_subnet", "run_lan_lists", "avahi_browse_available", "avahi_active", "avahi_browse", "run_lan_services", "dns_local", "lan_domain_has_sync", "run_lan_domain", "Path", "config"]
