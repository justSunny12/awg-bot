"""api.py — договор модуля host: порт sshd хоста, факты о самом хосте, замеры, поколение AWG.

Порт живёт в двух местах, и они обязаны совпадать: в настройках агента (его держит
таблица файервола) и у самого sshd. Чтения отвечают, что на хосте по факту (кто слушает
порт, что слушает sshd, что он применит из конфига, чей это конфиг); смена порта — одно
задание с проверками до перезапуска и откатом файлов, если sshd новый конфиг не принял.
Программа чтения отказала или не ответила в срок — отказ вызова (`failed`,
`unavailable{why: program}`), а не пустой ответ: «не узнать» — не «никто не слушает».

Порт, который слушает sshd (`sshd_listening`), — три различимых исхода: порты узнаны
(непустой ответ), sshd не запущен (пустой ответ: программы ответили, слушателя нет),
узнать не удалось (отказ вызова с кодом причины). Третий исход никогда не сводится ко
второму.

Факты о хосте (замеры `/proc` и файловых систем, загрузка, вердикт SMART, слово питания
платы, модуль ядра AWG, другие хозяева файервола) — тоже здесь: агент файлов ядра не
читает. «Нечем посмотреть» (программы нет) у вердикта и слова питания — ответ `None`.

Классы: все операции — `agent`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.core.host.model import (DEV, PORTS, AwgGen, AwgModule, Boot, Gen, Kernels, Metrics, PortHolder, PortPut,
                                    PruneHow, Rivals, Smart, SshdOwner)
from awgbot.core.job.model import JobId, Started
from awgbot.core.model import Ran
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Min, Port


class Api(Protocol):
    # ── sshd ─────────────────────────────────────────────────────────────────
    @read
    def port_busy(self, port: Port) -> PortHolder | None:
        """Кто слушает порт (TCP или UDP, любой адрес); `None` — порт свободен. sshd на
        своём текущем порту — тоже «занято»."""

    @read(time="apply")              # `sshd -T` на слабом хосте идёт секунды: срок программы — прежние 20 с
    def sshd_effective(self) -> Annotated[tuple[Port, ...], Max(PORTS)]:
        """Порты из `sshd -T` — то, что sshd применит из конфига, в его порядке. Не узнать —
        отказ тех же кодов, что у `sshd_listening`. Каталога /run/sshd нет (служба sshd
        остановлена) — чтение заводит его (0755), как юнит службы: без него `sshd -T` отказывает."""

    @read(time="apply")
    def sshd_listening(self) -> Annotated[tuple[Port, ...], Max(PORTS)]:
        """Порты, которые sshd слушает сейчас (факт, не конфиг), по возрастанию: сокеты,
        которые держит настоящий sshd (его бинарь, uid 0 — имя процесса подделывается); при
        socket-активации (ssh.socket запущен или включён), пока службы ssh нет на сокете, —
        потоковые адреса `Listen` ssh.socket, которые держит процесс 1; таких нет — из `sshd -T`,
        в его порядке (перед ним, как у `sshd_effective`, может завестись каталог /run/sshd).

        Исходы: порты узнаны — непустой ответ; **sshd не запущен** — пустой ответ (`ss`
        ответил, сокетов настоящего sshd нет, ssh.socket не запущен и не включён); **узнать не
        удалось** — отказ с кодом причины и программой (`data.program` — `ss`, `systemctl`
        или `sshd`): программы нет на хосте — `unavailable{why: program}`; не запустилась —
        `failed{why: spawn}`; не ответила в срок — `failed{why: timeout}`; отказала
        ненулевым кодом — `failed{why: exit}` (`data.code`); текст программы — `detail`.
        Пустого ответа при любом отказе программ нет."""

    @read(time="apply")              # база OMV отвечает секундами: срок программы — прежние 20 с
    def sshd_owner(self) -> SshdOwner:
        """Владелец sshd_config: OMV (его база и шапка файла), иная программа (шапка
        «auto-generated / managed by / do not edit» в файле или drop-in'е) или никто. Файл
        не читается, база OMV не ответила — это не отказ: по тому, что прочиталось. Слова
        «где менять порт» по `kind` — у бота."""

    @read(time="apply")
    def omv_firewall_rules(self) -> Annotated[int, Min(0)]:
        """Сколько правил файервола задано в OMV; не OMV или база не ответила — 0."""

    @act
    def sshd_port_put(self, port: Port) -> Started:
        """Перевести sshd на порт — заданием `sshdport` (до `PORT_PUT_S`): все файлы конфига
        прочитаны и проверены до первой записи, `Port` переписан, `sshd -t`, `sshd -T`
        называет ровно новый порт, при socket-активации — drop-in сокета, перезапуск, на
        порту есть слушатель IPv4. Любой провал — файлы как были и, если перезапуск уже шёл,
        перезапуск обратно. Исход — `job.wait`: `Ran[Literal["done"]]`; отказы исполнителя
        — `sshd_read`, `sshd_listen` (порт задан через ListenAddress — поправить руками),
        `sshd_write`, `sshd_check` (текст `sshd -t` — в `Ran.text`), `sshd_effective`,
        `sshd_restart`, `sshd_silent`, `sshd_slow`, `sshd_program`, `tool_missing`; данные
        причины — `port_put_result`. Идёт такое же задание — `busy{why: job}`; отказы входа заданий — по правилу `job.model`."""

    @read
    def port_put_result(self, job: JobId) -> PortPut:
        """Данные законченного задания смены порта: переписанные файлы, файл, на котором
        остановилось, порты, которые применил бы sshd, программа, которая не ответила.
        Задания нет, оно чужое или ещё идёт — `invalid{why: unknown, path: job}`."""

    # ── факты о хосте ────────────────────────────────────────────────────────
    @read
    def boot(self) -> Boot:
        """Загрузка хоста: идентификатор и момент. Не прочитано — `failed{why: read}`."""

    @read
    def metrics(self) -> Metrics:
        """Замеры хоста одним чтением: процессор, память, файловые системы, время работы,
        блочное устройство корня, температура, признак платы со словом питания. Чего не
        прочитать — `None` в своём поле; отказа нет, пока прочиталось хоть что-то; не
        прочиталось ничего — `failed{why: read}`."""

    @read
    def fw_rivals(self) -> Rivals:
        """Стоят ли на хосте другие хозяева правил файервола: ufw (включён в своём конфиге),
        firewalld (служба активна)."""

    @read(time="apply")              # `smartctl` будит диск и ждёт его: срок программы — прежние 15 с
    def smart(self, dev: Annotated[str, Max(DEV)]) -> Smart | None:
        """Вердикт SMART диска `dev` (`/dev/<имя блочного устройства>`) — по битам кода
        возврата `smartctl -H`, не по словам вывода: ошибка открытия устройства тоже пишет
        «failed». `None` — вердикта нет: `smartctl` на хосте не стоит либо устройство SMART
        не отдаёт. `None` — «не смотрели», а не «здоров»."""

    @read
    def throttled(self) -> Annotated[int, Min(0)] | None:
        """Слово состояния питания платы (биты — недонапряжение, ограничение частоты,
        троттлинг: сейчас и с загрузки) — из файла прошивки, без него — `vcgencmd
        get_throttled`. `None` — ни того, ни другого на хосте нет: спросить нечем."""

    @read(time="apply")              # `modinfo` на слабом хосте с холодным диском идёт секунды
    def awg_module(self) -> AwgModule:
        """Версия и srcversion модуля amneziawg из `modinfo` — модуль на диске для
        запущенного ядра. `modinfo` модуля не нашёл — обе строки пусты."""

    @read(time="apply")
    def kernels(self) -> Kernels:
        """Сколько ядер установлено, для скольких из них модуля amneziawg на диске нет и
        какие это ядра (имена — до `KERNELS`, по возрастанию; их называет событие шлюза)."""

    @act(time="script")
    def awg_prune(self) -> Ran[PruneHow]:
        """Убрать сборки прежних тегов модуля ядра. Отказы исполнителя: `no_manifest`,
        `awg_untagged`, `awg_tag_mismatch`, `awg_old_loaded` (работает модуль прежних
        исходников — сначала перезагрузка). Предупреждение `dkms_remove`.
        Каталога скриптов поставки нет — `unavailable{why: scripts}`."""

    # ── поколение AWG этого хоста ────────────────────────────────────────────
    @read
    def awg_gen(self) -> AwgGen:
        """Поколение AmneziaWG этого хоста из файла состояния хоста. Файла нет — первое
        поколение без переезда; файл есть, а не прочитан — `failed{why: read}`."""

    @act
    def awg_gen_put(self, applied: Gen, target: Gen | None) -> bool:
        """Записать поколение основного интерфейса и цель переезда (`None` — переезда нет)
        целиком; прочие строки файла (их пишет установщик) сохраняются. Запись атомарна;
        то же содержимое — файл не трогается (`false`); не записан — `failed{why: write}`."""


# Роли хоста, которым открыта каждая операция: операция есть у роли, чей агент её зовёт, а чтения
# терминала и операции без вызывающего — у роли, чей это ресурс. Служба хоста другой роли операции
# не регистрирует (`unknown_op`): агент шлюза не поставит таблицу файервола сервера и не заведёт
# интерфейс сервера, даже если его код или разводка ошиблись.
_BOTH: Final = frozenset({"awg_gen", "awg_module", "boot", "fw_rivals", "kernels", "metrics", "port_busy",
                          "port_put_result", "smart", "sshd_effective", "sshd_listening", "sshd_owner",
                          "sshd_port_put", "throttled"})
SERVED: Final = {"server": _BOTH | frozenset({"awg_gen_put", "awg_prune"}),
                 "gateway": _BOTH | frozenset({"omv_firewall_rules"})}
