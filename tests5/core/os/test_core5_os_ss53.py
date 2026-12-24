"""Слушатели UDP :53 из вывода `ss` (`core/os/ss53.py`) — одно правило разбора у привязки резолвера сервера и шлюза.

Цена ошибки: правило, разошедшееся у двух привязок, — сервер и шлюз по-разному решают, чей сокет; `*` не узнан —
чужой на всех адресах не виден; IPv6 или системный резолвер приняты за помеху — ложная тревога; главный процесс не
первым в строке — свой резолвер назван чужим.
"""
from __future__ import annotations

from awgbot.core.os.ss53 import listeners53

OUT = "\n".join([
    'UNCONN 0 0 *:53 *:* users:(("dnsmasq",pid=10,fd=4))',
    'UNCONN 0 0 192.0.2.1%awg0:53 0.0.0.0:* users:(("dnsmasq",pid=11,fd=4),("dnsmasq",pid=12,fd=4),'
    '("dnsmasq",pid=11,fd=5))',
    'UNCONN 0 0 [::]:53 [::]:* users:(("dnsmasq",pid=13,fd=4))',
    'UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=14,fd=13))',
    'UNCONN 0 0 198.51.100.7:5353 0.0.0.0:* users:(("avahi",pid=15,fd=12))',
    'UNCONN 0 0 203.0.113.9:53 0.0.0.0:* users:(("' + "n" * 33 + '",pid=16,fd=3))',
    "короткая строка",
])


def test_listeners_are_read_by_the_one_rule():
    assert list(listeners53(OUT, 32)) == [
        ("0.0.0.0", "dnsmasq", (10,)),
        ("192.0.2.1", "dnsmasq", (11, 12)),
        ("203.0.113.9", None, (16,)),
    ]


def test_a_process_name_up_to_the_limit_is_kept():
    line = 'UNCONN 0 0 203.0.113.9:53 0.0.0.0:* users:(("' + "n" * 32 + '",pid=16,fd=3))'
    assert list(listeners53(line, 32)) == [("203.0.113.9", "n" * 32, (16,))]
