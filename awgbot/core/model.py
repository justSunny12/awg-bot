"""model.py — общие типы договора службы хоста: исход исполнения на хосте, причины
отказов, предупреждения.

Службу хоста зовут операциями модулей (`core/<модуль>/api.py`). Ответов два вида, и
третьего нет:

- **отказ операции** (`ApiError` провода: `invalid`, `denied`, `busy`, `stale`, `limit`,
  `unavailable`, `failed`, `timeout`) — операция не начата или её исход неизвестен.
  Причина — `data.why` из перечня этого файла по имени отказа; текст системы (слово
  errno, хвост вывода программы) — только `data.detail` типа `SysText`. Клиент службы
  хоста в ядре агента (`agent/kernel/host`) переводит отказ один в один в `HostRefusal`
  (`op`, `code` — имя отказа, `why`, `detail`);
- **исход исполнения** (`Ran[H]`) — программа, скрипт поставки или цепочка шагов на
  хосте доведены до конца: успехом, отказом исполнителя или его снятием по сроку.

Правило границы (одно на все модули): ничего не тронуто — отказ операции; исполнитель
запускался — `Ran` (и отказ скрипта, и снятие по сроку). Чтение, которому программа
отказала, — отказ `failed` («не узнать» — не «нет»), а не пустой ответ.

Общие коды — любой операции, которая запускает программу или читает и пишет файл хоста; докстроки операций
их не повторяют: программы нет — `unavailable{why: program}`; не запустилась — `failed{why: spawn}`;
ответила кодом, которого вызывающий не принял, — `failed{why: exit}`; не ответила в срок —
`failed{why: timeout}`; вывод программы не разобран — `failed{why: output}`; файл не прочитан или не записан —
`failed{why: read | write}` (`data.path`).

Код причины исполнителя называет сам исполнитель: строка скрипта поставки несёт код в
скобках (`ОШИБКА[link_down]: слова`, `ВНИМАНИЕ[dns_down]: слова`), служба хоста читает
только код и сверяет его с перечнем; слова после кода — человеку у терминала. Шаги самой
службы хоста называют код так же. Слов для человека в договоре нет: слова по кодам —
у бота и `render`. Решений по `Ran.text` и `detail` не принимают нигде.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Generic, Literal, TypeVar

from awgbot.proto.types import Max, SysText

WARNS: Final = 16                        # предупреждений в одном исходе

# ── исход исполнения ─────────────────────────────────────────────────────────
#   ok       исполнено; `how` — как именно (вариант из перечня операции)
#   refused  исполнитель отказал по существу; `why` — код причины; что он оставил на
#            хосте, говорит докстрока операции по коду причины («прежнее возвращено»,
#            «не тронуто»)
#   timeout  исполнитель снят службой хоста по её сроку: сделанное до снятия осталось
End = Literal["ok", "refused", "timeout"]

# Причина отказа исполнителя — закрытый перечень. `unknown` — исполнитель отказал, а кода
# не назвал (строка без кода или код вне перечня — строка журнала службы хоста): текст —
# в `Ran.text`.
Why = Literal[
    # общее
    "unknown", "usage", "not_root", "arg_missing", "arg_shape", "tool_missing", "self_install",
    "read", "state_write", "locked", "nft_rejected", "pkg_install",
    # линки (слот, шлюз)
    "no_conf", "conf_incomplete", "conf_rejected", "no_next", "link_down",
    "link_down_reverted", "link_down_prev", "port_taken", "no_endpoint", "awg_gen1", "syncconf",
    "quarantine_rejected",
    # аплинк шлюза
    "uplink_unnamed", "uplink_no_table_off", "uplink_backup", "uplink_write", "uplink_down_reverted",
    "uplink_prev_lost", "uplink_prev_write", "uplink_down_prev", "wan_unknown",
    # полная обвязка шлюза (`--apply`: задание после сопряжения, перезапуск юнита обвязки)
    "apply_wait", "iface_down", "subnet_unknown", "pairing",
    "lan_busy", "lan_no_subnet", "lan_no_addr", "lan_no_uplink", "lan_port53", "lan_table",
    # резолверы (пользователей, администратора, локальной сети шлюза)
    "no_addrs", "no_dnsmasq", "dnsmasq_test", "dnsmasq_down", "last_addr",
    # резолвер пользователей сервера: порт держит системная служба dnsmasq, и она — DNS самого хоста
    "dnsmasq_host_dns",
    # то же, а прогону снос не разрешён (загрузка, откат, обновление — их строку администратор не увидит)
    "dnsmasq_system",
    # помощники локальной сети шлюза: свои списки, записи сервисов
    "lists_busy", "untouched", "sync_shape", "write_reverted", "svc_empty", "svc_whitelist",
    # помощник списков VPN-транзита (`lanlists`): фид доменов и подсети
    "feed_untouched", "feed_short", "feed_backup", "feed_src", "feed_absent", "feed_fetch",
    "nets_absent", "nets_fetch", "nets_untouched",
    # интерфейс сервера и модуль ядра
    "module", "iface_down_removed", "no_manifest", "awg_untagged", "awg_tag_mismatch", "awg_old_loaded",
    "no_apt", "no_headers", "src_cache", "src_fetch", "sha_mismatch", "tools_version", "module_build",
    "module_busy",
    # порт sshd (задание `sshdport`; данные причины — `host.port_put_result`)
    "sshd_read", "sshd_listen", "sshd_write", "sshd_check", "sshd_effective", "sshd_restart", "sshd_silent",
    "sshd_slow", "sshd_program",
    # шаги самой службы хоста вокруг исполнителя
    "spawn", "unit_restore", "input_write",
]

# Предупреждение удавшегося исполнения: дело сделано, но не всё. Перечень закрыт.
Warn = Literal[
    # обвязка шлюза
    "slot_foreign", "uplink_unseen",
    # модуль ядра
    "dkms_remove", "iface_not_down", "iface_not_up", "src_not_cached", "reboot_needed",
    # помощник своих списков
    "fill_skipped",
    # резолвер пользователей сервера: системная служба dnsmasq держала порт его адреса — выключена
    "dnsmasq_disabled",
]

H = TypeVar("H")


@dataclass(frozen=True)
class Ran(Generic[H]):
    """Исход исполнения на хосте. Инварианты (держит служба хоста, проверяет кодек через
    `wire_problem`): `end == "ok"` — `how` назван, `why` нет; `end == "refused"` — `why`
    назван, `how` нет; `end == "timeout"` — нет ни того, ни другого; `warns` — только при
    `ok`. `text` — хвост вывода исполнителя, вычищенный от ключей и обрезанный службой
    хоста: показать человеку или положить в журнал; пусто — исполнитель молчал."""
    end: End
    how: H | None = None
    why: Why | None = None
    warns: Annotated[tuple[Warn, ...], Max(WARNS)] = ()
    text: SysText = ""

    def wire_problem(self) -> str | None:
        """Имя нарушенного инварианта; `None` — исход по форме."""
        if self.end == "ok":
            return None if self.how is not None and self.why is None else "ran_ok"
        if self.warns:
            return "ran_warns"
        if self.end == "refused":
            return None if self.why is not None and self.how is None else "ran_refused"
        return None if self.how is None and self.why is None else "ran_timeout"


# ── причины отказа операции (`ApiError.data["why"]`; у клиента — `HostRefusal.why`) ──
# busy — ничего не тронуто, повтор имеет смысл
BusyWhy = Literal[
    "lock",       # замок своего скрипта или интерфейса не дождались
    "script",     # замок обвязки шлюза держит чужой прогон скрипта
    "ours",       # своя транзакция аплинка уже идёт или ещё начинается
    "job",        # идёт задание (`data.kind` — `job.model.JobKind`): того же вида либо, у установки,
                  # восстановления и отката набора, любого
    "update",     # идёт установка, фиксация, откат или восстановление (замок установки занят либо архив
                  # как раз принимается — `update.state`)
    "xtables",    # замок xtables занят
]
# unavailable — подсистемы на этом хосте нет; повтор без вмешательства не поможет
UnavailableWhy = Literal[
    "scripts",        # каталога скриптов поставки нет
    "script",         # помощника локальной сети нет на диске
    "program",        # программы нет на хосте (`data.program`)
    "admin_dns",      # экземпляра резолвера администратора нет
    "not_deployed",   # обвязка маршрутизации не развёрнута
    "params",         # значений обвязки маршрутизации хоста служба хоста не принимала (`route.host_put`)
]
# failed — команда хоста отказала там, где исполнителя с исходом нет (чтение, запись
# файла, systemd); `detail` — текст системы. У `read` и `write` над файлом хоста — ещё
# `data.path`: полный путь файла, который не прочитался или не записался, — там, где
# операция его называет (`files.export`, `iface.heads`, операции над конфигом интерфейса);
# у клиента — `HostRefusal.path`
FailedWhy = Literal[
    "read", "write", "check", "test", "list", "load", "reload", "output", "absent", "inactive",
    # программа не ответила в срок и задания systemd над юнитом не ставила (чтение, проверка, ссылки юнита,
    # `daemon-reload`, `awg-quick down`), в том числе срок операции чтения вышел между программами
    "timeout",
    "exit",           # программа чтения отказала ненулевым кодом (`data.program`, `data.code`)
    "stop", "restart", "enable", "disable", "down", "spawn",
    "lock", "prev", "store", "no_private_key",
    "no_iface", "device", "bind",
]
# invalid — вход не прошёл проверку службы хоста (`data.path` — место, `data.why` — что не так)
InvalidWhy = Literal[
    "shape", "unknown", "twice", "duplicate", "empty", "enum", "extra", "missing", "required", "range",
    "absent", "in_use", "ips", "link", "mismatch", "name", "set", "domain", "whitelist",
    "no_exec",
    "fd_kind",        # дескриптор не обычного файла (канал, сокет, устройство: чтение могло бы не кончиться)
]
# denied — состояние не даёт права; отказы самого провода (класс клиента, актор, привет) — слова
# `proto/errors.WIRE_WHY["denied"]`, не этого перечня
DeniedWhy = Literal[
    "copy",                               # файл восстановления из резервной копии не тот (`update.restore`)
    "older",                              # выпуск старше установленного (`update.apply`; `data.installed`,
                                          # `data.version`): назад — только `awg-bot rollback` по снимку
    # подпись выпуска (`update.apply`; коды проверки — `core/verify.py`)
    "no_sig", "no_keys", "keys", "sig_shape", "unknown_key", "bad_signature", "sha_mismatch",
    "no_version", "archive", "version_mismatch",
]
# limit — ответ или вход больше предела договора (`data.why` — что, `data.max` — предел)
LimitWhy = Literal["confs", "counters", "domains", "file", "opt_value", "sets"]
# stale — поколение не новее принятого при другом образе (`data.gen` — принятое); причины нет
# timeout — `systemctl` над юнитом снят по сроку: задание systemd поставлено или идёт, исход не узнан — судить по
# состоянию юнита; причина названа всегда (`data.program`, `data.seconds`). Срок чтения — не `timeout`, а
# `failed{why: timeout}`: там ничего не начато
TimeoutWhy = Literal[
    "unit",       # `systemctl` снят по сроку, задание systemd над юнитом поставлено или идёт
]

__all__ = ["WARNS", "End", "Why", "Warn", "H", "Ran", "BusyWhy", "UnavailableWhy", "FailedWhy", "InvalidWhy",
           "DeniedWhy", "LimitWhy", "TimeoutWhy"]
