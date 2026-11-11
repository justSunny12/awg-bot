"""
nftguard/ — файервол ВПС таблицей nftables `inet awg_bot_guard` (части: common —
константы, спецификация и ошибка; allow — вайтлист SSH с удержанием прежних
адресов имён и наборы без пересечений; collect — вайтлист, порты, подсети и линки с
живого хоста и conf; tocore — спецификация в виде договора core; render — текст
таблицы тем же сборщиком, что у core; apply — принятая и пробная таблица, чтение
наборов и сверка — через core).

Пакет — ЕДИНСТВЕННАЯ точка файервола хоста: nft-таблица `inet awg_bot_guard`.
Что в ней должно стоять, решает этот слой (спецификация из настроек, базы и
живого хоста); собирает текст, ставит таблицу в ядро, пишет файл загрузки,
закрепляет его загрузку при старте системы и возвращает тактом — core
(`awgbot/core/fw/host`). Пробная постановка (таблица на срок, без файла
загрузки) — тоже его: по сроку он сам возвращает принятую.

До этого на пути SSH-пакета из туннеля стояло четверо ворот (nft-таблица
harden'а, цепочка iptables AWGBOT_SSH, PostUp-страж в conf интерфейса, sshd
Match Address) плюс ufw рядом, и отказ на любых выглядел одинаково. Теперь
ворота одни:

  • статика (порт SSH, внешний вайтлист, порты интерфейсов, подсети туннеля,
    политика INPUT/FORWARD) — из conf/app.yaml (`firewall.*`, `network.*`);
  • динамика (адреса устройств админа, которым открыт SSH из туннеля) — set
    `admin4`, бот правит его по событию и сверяет каждый тик; им же открыт
    путь к другим пирам туннеля (шлюз, устройства друг друга) — прочим пирам
    друг до друга пути нет; им же — адреса в туннеле локальных сетей шлюзов
    (routing.lan_space), прочим пирам туда drop;
  • частные адреса назначения из туннеля пользователей и линков во внешний
    интерфейс не уходят (и в NAT-only форме) — адрес в туннеле без таблицы
    awg_lan_map и старая закладка на настоящий адрес сети шлюза не уходят к
    провайдеру;
  • всё вместе лежит в /etc/nftables.d/awg-bot-guard.nft, который грузит
    nftables.service ДО подъёма интерфейсов — fail-closed с загрузки, без
    PostUp-строк и без окна «интерфейс поднялся, бот ещё не реассертил».

NAT пользователей — тоже здесь (host-режим): цепочка postrouting маскарадит
подсети туннеля во всё, что не awg-интерфейс. Раньше его давал обвяз условной
маршрутизации, и чистый хост без него оставался без интернета для пользователей.
Поэтому таблица существует ВСЕГДА:
при firewall.enabled=false — в «NAT-only» форме (наборы и postrouting, без
фильтрующих цепочек), при включённом файерволе — целиком. «Выключить
файервол» снимает фильтр, но не NAT.

Применение — всегда атомарная замена таблицы (`table X; delete table X;
table X {…}` одним `nft -f`): нет момента с полупустой цепочкой. Сверка по
тику дешёвая: текст желаемой таблицы сравнивается с файлом (без exec), живой
set — одним `nft -j list set`.

Хост видит пиров с настоящими адресами → пер-пирный SSH (set устройств
админа) и своя цепочка FORWARD.
"""
from __future__ import annotations

from .common import log, TABLE_FAMILY, TABLE_NAME, TABLE, RULES_DIR, RULES_FILE, MAIN_CONF, UFW_CONF, ROLLBACK_SECONDS, SET_ALLOW4, SET_ALLOW6, SET_TUNNEL_NETS, SET_TUNNEL_ADMIN, SET_LINK_PEERS, SET_TG_POOL, SET_TG_SEEN, SET_TG_OUT, TG_OUT4, DEFAULT_TG_POOL, PRIVATE4, GuardError, GuardSpec, enabled
from awgbot.core.fw.host.parts import noverlap
from .allow import HOST_MARK, file_hosts, resolve_entries, ssh_allow
from .collect import _resolve_cache, _RESOLVE_TTL, _RESOLVE_TIMEOUT, _getaddrinfo_timed, classify, _resolve, resolve_allow, _ports_from_conf, listen_ports, tunnel_nets, build_spec, _peer_link_ifs, _tunnel_ifs, wan_ifaces, link_ifaces, link_peer_addrs, link_channel_port, _nat_exclude_ifs, _is_v4, quarantine_ifaces, guest_zone, tg_pool
from .tocore import to_host
from .render import render
from .apply import read_file, accepting_trial, apply, reconcile, remove, try_apply, try_end, try_left, accepted, nat_covers, table_present, live_set, live_set_counters, relay_packets, ufw_active, firewalld_active, status

__all__ = ["log", "TABLE_FAMILY", "TABLE_NAME", "TABLE", "RULES_DIR", "RULES_FILE", "MAIN_CONF", "UFW_CONF", "ROLLBACK_SECONDS", "SET_ALLOW4", "SET_ALLOW6", "SET_TUNNEL_NETS", "SET_TUNNEL_ADMIN", "SET_LINK_PEERS", "SET_TG_POOL", "SET_TG_SEEN", "SET_TG_OUT", "TG_OUT4", "DEFAULT_TG_POOL", "PRIVATE4", "GuardError", "GuardSpec", "enabled", "HOST_MARK", "noverlap", "file_hosts", "resolve_entries", "ssh_allow", "_resolve_cache", "_RESOLVE_TTL", "_RESOLVE_TIMEOUT", "_getaddrinfo_timed", "classify", "_resolve", "resolve_allow", "_ports_from_conf", "listen_ports", "tunnel_nets", "build_spec", "_peer_link_ifs", "_tunnel_ifs", "wan_ifaces", "link_ifaces", "link_peer_addrs", "link_channel_port", "_nat_exclude_ifs", "_is_v4", "quarantine_ifaces", "guest_zone", "tg_pool", "to_host", "render", "read_file", "accepting_trial", "apply", "reconcile", "remove", "try_apply", "try_end", "try_left", "accepted", "nat_covers", "table_present", "live_set", "live_set_counters", "relay_packets", "ufw_active", "firewalld_active", "status"]
