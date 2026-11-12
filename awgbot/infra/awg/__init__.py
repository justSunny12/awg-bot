"""
awg/ — единственный слой взаимодействия с сервером AmneziaWG.

Части: common — подавление самозаписи, замок правки конфига, AwgError,
валидация; seam — чтение и запись файлов кодом и слова отказов команд зоны;
parsers — чистые парсеры conf и dump; params — живые параметры сервера,
топология, ключи; peers — применение конфига, добавление и удаление пира;
blocks — блокировки и снятие прежних ворот SSH; server — статистика,
статус сервиса, перезапуск.

На хосте команды и правку файлов интерфейса исполняет служба хоста. Гостевой
экземпляр исполняет свои сам, в своей зоне — только через исполнитель зоны
(`infra/zonexec.py`, закрытый перечень программ), прямо из модуля, где
составляется команда (`iface_zone`, `peers`, `params`, `server`, `blocks_zone`).

Модуль делится на:
  • чистые парсеры (parse_*) — без сервера, тестируются против реальных выводов;
  • функции, дёргающие сервер (read_*, add_peer, block_ip, show_dump, ...).

Крипто-материал (обфускация, серверный pubkey, psk, ListenPort) читается ЖИВЫМ
из файлов интерфейса — не хардкодится, чтобы переустановка сервера не ломала
конфиги молча.
"""

from __future__ import annotations

from awgbot.common import config   # noqa: F401

from .common import log, _writing, mutation_lock, writing, is_writing, last_self_write, AwgError, _RE_PUBKEY, _RE_IP, _validate_key, _validate_ip
from .seam import read_file, read_local, write_file, copy_file
from .parsers import _OBFUSCATION_KEYS, _extract_param, parse_interface_params, parse_occupied_ips, parse_dump, _split_conf, _build_conf, _peer_block
from .params import _params_lock, _params_cache, _params_cached_at, PARAMS_TTL_SECONDS, iface_of, conf_path, invalidate_server_params, read_server_params, read_occupied_ips, detect_topology, gen_keypair, pubkey_of
from .peers import apply_config, _backup_conf, _restore_conf, add_peer, remove_peer
from .addrs import ensure_second_address, drop_second_address, with_second, without, conf_view, iface_addrs
from .blocks import block_ip, unblock_ip, blocked_ips, blocked_ip_counts, is_blocked, _LEGACY_SSH_CHAIN, gated_ifaces, remove_legacy_ssh_gate
from .server import SYS_NET, show_dump, awg_responding, watch_root, _boot_time_iso, service_started_at, restart_server

__all__ = ["log", "_writing", "mutation_lock", "writing", "is_writing", "last_self_write", "AwgError", "_RE_PUBKEY", "_RE_IP", "_validate_key", "_validate_ip", "read_file", "read_local", "write_file", "copy_file", "_OBFUSCATION_KEYS", "_extract_param", "parse_interface_params", "parse_occupied_ips", "parse_dump", "_split_conf", "_build_conf", "_peer_block", "_params_lock", "_params_cache", "_params_cached_at", "PARAMS_TTL_SECONDS", "iface_of", "conf_path", "invalidate_server_params", "read_server_params", "read_occupied_ips", "detect_topology", "gen_keypair", "pubkey_of", "apply_config", "_backup_conf", "_restore_conf", "add_peer", "remove_peer", "block_ip", "unblock_ip", "blocked_ips", "blocked_ip_counts", "is_blocked", "_LEGACY_SSH_CHAIN", "gated_ifaces", "remove_legacy_ssh_gate", "SYS_NET", "show_dump", "awg_responding", "watch_root", "_boot_time_iso", "service_started_at", "restart_server", "config", "ensure_second_address", "drop_second_address", "with_second", "without", "conf_view", "iface_addrs"]
