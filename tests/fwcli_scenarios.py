"""Сценарии команды `awg-bot firewall …` для сверки с эталоном вывода.

Эталон (`tests/fixtures/firewall_cli_golden.json`) снят с команды, которая
ходила в модуль файервола в своём процессе над той же базой, что и бот; та же
команда поверх сокета агента обязана дать тот же вывод, те же коды возврата,
те же сообщения в чат (их теперь шлёт процесс службы), те же записи настроек и
те же постановки таблицы.

Сценарий — начальное состояние и шаги. Шаг — список аргументов команды или
действие вокруг неё:
  {"expire": True}   проба кончилась без команды; `True` — и срок её вышел
  {"chat": False}    сообщение в чат не уходит (Telegram не отвечает)
  {"refuse": op}     служба хоста отказывает в операции `op` («не отвечает»)
  {"live": [...]}    набор устройств администратора в ядре
  {"answers": [...]} ответы человека в терминале для следующей команды
  {"aged": N}        срок последней кончившейся пробы — N секунд назад
  {"down": True}     служба хоста лежит: сборка таблицы отказывает (внешние
                     интерфейсы не узнать), операции таблицы — «не отвечает»

Начальное состояние: фильтр, список входа, устройства администратора, есть ли
принятая таблица, прочие открытые порты (`tcp`, `udp`).

Адреса — только IPv4 без имён: имя резолвится, и вывод зависел бы от резолва.
"""
from __future__ import annotations

A = "203.0.113.7/32"
B = "198.51.100.9/32"
ADMIN = ["10.8.1.2"]

TUNNEL_NETS = ["10.8.1.0/24"]
UDP_PORTS = [51820]
HOST_DOWN = "DUMMY-host-down"            # слова отказа сборки таблицы: их складывает прежний слой


def _s(steps, enabled=False, allow=(), admin=(), accepted=True, tcp=(), udp=()):
    start = {"enabled": enabled, "allow": list(allow), "admin": list(admin), "accepted": accepted}
    if tcp or udp:
        start.update(tcp=list(tcp), udp=list(udp))
    return {"start": start, "steps": steps}


SCENARIOS: dict[str, dict] = {
    "status_off": _s([["status"]]),
    "status_on": _s([["status"]], enabled=True, allow=[A], admin=ADMIN),
    "status_on_drift": _s([{"live": []}, ["status"]], enabled=True, allow=[A], admin=ADMIN),
    "setup_status_confirm": _s([["setup", "--allow", "203.0.113.7, 198.51.100.0/24", "--yes"], ["status"],
                                ["confirm"]]),
    "setup_rollback_setup": _s([["setup", "--allow", "203.0.113.7", "--yes"], ["rollback"],
                                ["setup", "--allow", "198.51.100.9", "--yes"]]),
    "setup_chat_down": _s([{"chat": False}, ["setup", "--allow", "203.0.113.7", "--yes"]]),
    "setup_long_term": _s([["setup", "--allow", "203.0.113.7", "--yes", "--rollback-seconds", "900"]]),
    "setup_bad_term": _s([["setup", "--allow", "203.0.113.7", "--yes", "--rollback-seconds", "мусор"]]),
    "setup_empty_allow": _s([["setup", "--allow", "", "--yes"]]),
    "setup_bad_address": _s([["setup", "--allow", "мусор", "--yes"]]),
    "setup_twice": _s([["setup", "--allow", "203.0.113.7", "--yes"], ["setup", "--allow", "198.51.100.9", "--yes"]]),
    "setup_after_expired": _s([["setup", "--allow", "203.0.113.7", "--yes"], {"expire": True},
                               ["setup", "--allow", "198.51.100.9", "--yes"]]),
    "setup_core_refuses": _s([{"refuse": "host_try"}, ["setup", "--allow", "203.0.113.7", "--yes"]]),
    "setup_wizard": _s([{"answers": ["203.0.113.7", "8443", "-", "y"]}, ["setup"]]),
    "confirm_expired": _s([["setup", "--allow", "203.0.113.7", "--yes"], {"expire": True}, ["confirm"]]),
    "confirm_cut": _s([["setup", "--allow", "203.0.113.7", "--yes"], {"expire": False}, ["confirm"]]),
    "confirm_none_off": _s([["confirm"]]),
    "confirm_none_on": _s([["confirm"]], enabled=True, allow=[A]),
    "confirm_right_after_rollback": _s([["deny", "198.51.100.9"], ["rollback"], ["confirm"]],
                                       enabled=True, allow=[A, B]),
    "rollback_now": _s([["setup", "--allow", "203.0.113.7", "--yes"], ["rollback"]]),
    "rollback_none": _s([["rollback"]]),
    "rollback_after_confirm": _s([["setup", "--allow", "203.0.113.7", "--yes"], ["confirm"], ["rollback"]]),
    "rollback_after_term": _s([["setup", "--allow", "203.0.113.7", "--yes"], {"expire": True}, ["rollback"],
                               ["rollback"]]),
    "rollback_after_cut": _s([["setup", "--allow", "203.0.113.7", "--yes"], {"expire": False}, ["rollback"]]),
    "off_during_trial": _s([["setup", "--allow", "203.0.113.7", "--yes"], ["off"]]),
    "off_without_trial": _s([["off"]], enabled=True, allow=[A]),
    "off_nat_refused": _s([{"refuse": "host_put"}, ["off"]], enabled=True, allow=[A]),
    "deny_on_confirm": _s([["deny", "198.51.100.9"], ["confirm"]], enabled=True, allow=[A, B]),
    "deny_absent": _s([["deny", "192.0.2.1"]], enabled=True, allow=[A]),
    "deny_partly_absent": _s([["deny", "192.0.2.1", "198.51.100.9"]], enabled=True, allow=[A, B]),
    "deny_last": _s([["deny", "203.0.113.7"]], enabled=True, allow=[A]),
    "deny_off": _s([["deny", "198.51.100.9"]], allow=[A, B]),
    "deny_empty": _s([["deny"]], enabled=True, allow=[A]),
    "allow_on": _s([["allow", "198.51.100.9"]], enabled=True, allow=[A]),
    "allow_on_present": _s([["allow", "203.0.113.7"]], enabled=True, allow=[A]),
    "allow_off": _s([["allow", "198.51.100.9", "203.0.113.7"]], allow=[A]),
    "allow_bad": _s([["allow", "мусор"]], enabled=True, allow=[A]),
    "allow_empty": _s([["allow"]], enabled=True, allow=[A]),
    "allow_refused": _s([{"refuse": "host_put"}, ["allow", "198.51.100.9"]], enabled=True, allow=[A]),
    "apply_off": _s([["apply"]]),
    "apply_on": _s([["apply"]], enabled=True, allow=[A]),
    "apply_refused": _s([{"refuse": "host_put"}, ["apply"]], enabled=True, allow=[A]),
    "help": _s([["bogus"]]),
    # устройства администратора при выключенном фильтре — в выводе, как прежде
    "status_off_admin": _s([["status"]], admin=ADMIN),
    "setup_off_admin": _s([["setup", "--allow", "203.0.113.7", "--yes"]], admin=ADMIN),
    # мастер: что показывает и оставляет по Enter — из настроек; прочие порты пишет сразу
    "setup_wizard_kept": _s([{"answers": ["", "", "", "y"]}, ["setup"]], allow=[A], admin=ADMIN, tcp=[8443],
                            udp=[51821]),
    "setup_wizard_cleared": _s([{"answers": ["203.0.113.7", "-", "53 5353", "y"]}, ["setup"]], tcp=[8443]),
    "setup_wizard_bad_ports": _s([{"answers": ["203.0.113.7", "80 x"]}, ["setup"]], tcp=[8443]),
    "setup_wizard_declined": _s([{"answers": ["203.0.113.7", "8443", "", "n"]}, ["setup"]]),
    # подтверждение без идущей проверки: давняя неподтверждённая — не помеха, недавняя — отказ
    "confirm_long_after_expired": _s([["deny", "198.51.100.9"], {"expire": True}, ["rollback"], {"aged": 7200},
                                      ["confirm"]], enabled=True, allow=[A, B]),
    "confirm_within_hour_after_expired": _s([["deny", "198.51.100.9"], {"expire": True}, ["rollback"],
                                             {"aged": 1800}, ["confirm"]], enabled=True, allow=[A, B]),
    "confirm_long_after_rollback_off": _s([["setup", "--allow", "203.0.113.7", "--yes"], ["rollback"],
                                           {"aged": 7200}, ["confirm"]]),
    # служба хоста лежит — отказ её словами, ничего не поставлено
    "setup_host_down": _s([{"down": True}, ["setup", "--allow", "203.0.113.7", "--yes"]]),
    "status_host_down": _s([{"down": True}, ["status"]], enabled=True, allow=[A], admin=ADMIN),
}
