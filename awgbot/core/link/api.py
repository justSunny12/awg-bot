"""api.py — договор модуля link: обвязка шлюза и линки стороны сервера (слот, пара) скриптами поставки под core."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.job.model import Started
from awgbot.core.link.model import (ENV_LINES, RSV_ARG, Conf, EnvLine, PairMode, PairScript, RsvMode, Script, SlotEnvLine,
                                    SlotMode, Transfer)
from awgbot.core.unit.model import UNIT_LINES, UnitEnvLine
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Max, Min, Net4, Port


class Api(Protocol):
    @act(time="script")
    def gw_link_apply(self, conf: Conf, iface_nets: Annotated[tuple[Net4, ...], Max(16)],
                      extra: Annotated[tuple[EnvLine, ...], Max(ENV_LINES)]) -> Script:
        """Конфиг линка шлюза — скриптом обвязки `--link-apply`: core собирает
        файл из строк по белому списку (ключ вне списка — `invalid`), окружение
        — из строк юнита обвязки (`extra` — сверх них: при сопряжении юнита ещё
        нет), скрипт сам сверяет конфиг вторым рубежом и ставит его (`syncconf`
        или down/up). В ответе — итог `link: unchanged|syncconf|restarted`."""

    @act(time="script")
    def gw_uplink_begin(self, conf: Conf, uplink_if: IfName,
                        keys: Annotated[tuple[UnitEnvLine, ...], Max(UNIT_LINES)],
                        wait: Annotated[int, Min(0), Max(300)]) -> Script:
        """Начать транзакцию аплинка: взять замок обвязки (ждать до `wait` с;
        занято — `busy`), записать ключи признания в юнит обвязки, поставить
        конфиг аплинка скриптом `--uplink` (копия прежнего остаётся у скрипта,
        юнит аплинка поднят). Замок остаётся у core до `gw_uplink_end` или до
        предельного срока удержания. Итог `uplink: unchanged|installed|refused`."""

    @act(time="script")
    def gw_uplink_end(self, uplink_if: IfName, commit: bool,
                      restore: Annotated[tuple[UnitEnvLine, ...], Max(UNIT_LINES)] = ()) -> Script:
        """Закончить транзакцию: `--uplink-commit` (копию прежнего прочь) или
        `--uplink-revert` (прежний назад и подъём); при откате `restore` —
        прежние строки юнита обвязки: возвращаются под тем же замком (не
        вернулись — `ok=False`); замок отпускается в любом исходе. Без начатой
        транзакции (перезапуск посреди неё) — шаг под коротким замком: откат по
        журналу агента; занято — `busy`; начало транзакции ещё идёт — `busy{why: ours}`."""

    @act(time="script")
    def gw_join(self, conf: Conf, channel_port: Port | None) -> Script:
        """Линк по токену с карантином (`--join`) при подключении шлюза командой."""

    @act
    def gw_join_finish(self, channel_port: Port | None,
                       env: Annotated[tuple[EnvLine, ...], Max(ENV_LINES)]) -> Started:
        """Полная обвязка после сопряжения (`--apply` стоящего конфига линка) —
        заданием (на свежем хосте ставит пакеты, идёт минуты): ответ — номер
        задания, итог — чтением `job.wait`; идёт такое же — `busy{why: job}`.
        Юнита ещё нет — подсеть пользователей, соседи и резолвер — в `env`."""

    @act(time="script")
    def gw_rsv_up(self, conf: Conf, admin_ips: Annotated[tuple[Addr4, ...], Max(64)]) -> Script:
        """Линк шлюза к резерву (`reserve-gw-setup.sh --up`): конфиг строками по
        белому списку вида `rsvlink`, адреса устройств администратора — в
        окружение скрипта (`ADMIN_IPS`). Повтор того же — без изменений."""

    @act(time="script")
    def gw_rsv(self, mode: RsvMode, arg: Annotated[str, Max(RSV_ARG)]) -> Script:
        """Прочие режимы скрипта линка к резерву: `status` (строки `ключ=значение`
        в `out`), `reassert`, `open` (`arg` — источники пересылки через запятую),
        `close`, `down`, `remove`, `tg` (`arg` — `on`/`off`: выход Bot API агента
        через линк). `arg` не по форме режима — `invalid`."""

    @read
    def gw_rsv_transfer(self) -> Transfer:
        """Счётчики линка к резерву (`awg show awgrsv transfer`, ключей в выводе нет)."""

    @act(time="script")
    def slot_run(self, mode: SlotMode, env: Annotated[tuple[SlotEnvLine, ...], Max(ENV_LINES)]) -> Script:
        """Режим скрипта линка слота до шлюза (`routing-link-setup.sh --<mode>`)
        на сервере. `env` — параметры слота окружением: только ключи из перечня
        скрипта (`LINK_IF`, `LINK_PORT`, `LINK_CIDR`, `ENDPOINT_HOST`,
        `LINK_KEEPALIVE`, `PEER_LAN_NETS`, `JOIN_ID`, `JOIN_PREV`, `LINK_I1`),
        значение — по форме своего ключа; иное — `invalid`. Окружение агента
        скрипту не наследуется. Идёт такой же прогон дольше 5 с — `busy`.
        Отказ скрипта — `ok=False` с выводом (строка «ОШИБКА: …»), срок (110 с)
        — `ok=False` со словами о сроке; `how` — итог `rekey: …` / `join: …`."""

    @act(time="script")
    def pair_run(self, mode: PairMode, env: Annotated[tuple[EnvLine, ...], Max(ENV_LINES)]) -> PairScript:
        """Режим скрипта линка пары серверов (`reserve-pair-setup.sh --<mode>`).
        `env` — только ключи из перечня скрипта (`PAIR_IF`, `PAIR_CIDR`,
        `PAIR_PORT`, `PAIR_ID`, `PAIR_PRIV`, `PAIR_PEER_PUB`, `PAIR_PSK`,
        `PAIR_ENDPOINT`, обфускация `JC`…`H4`), значение — по форме ключа (ключи
        — вида WireGuard); иное — `invalid`. Ключи идут скрипту окружением, не
        аргументами. Сроки и отказы — как у `slot_run`. `values` — что режимы
        `stage` и `rekey-stage` создали для второй стороны (открытые ключи,
        закрытый ключ и PSK второй стороны, обфускация); в `out` ключей нет."""
