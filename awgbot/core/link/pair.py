"""pair.py — линк пары серверов (резерв): скрипт `reserve-pair-setup.sh` под core.

Режимы — закрытый перечень (`PairMode`): приглашение, принятие, смена ключей
после кода, новый адрес второй стороны (без переподъёма линка), снятие. Ключи
второй стороны и PSK идут скрипту окружением (в аргументах их нет), каждый — по
форме ключа WireGuard; файлов скрипту агент не даёт. Каталог конфигов — константа core.

Режимы `stage` и `rekey-stage` создают ключи и печатают их строками
`КЛЮЧ=значение`: агент везёт их второй стороне (приглашение, тело `pair_ok`).
Вывод скрипта уходит вычищенным от ключей, поэтому значения идут отдельным
полем ответа — по перечню `VALUES` и форме на ключ; закрытый ключ своей
стороны (`PAIR_VPS_PRIV`) агенту не нужен и в ответ не попадает.
"""
from __future__ import annotations

import re
from typing import Final, Mapping

from awgbot.core.link import run as R
from awgbot.core.link.model import EnvLine, PairScript
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host

SCRIPT: Final = "reserve-pair-setup.sh"
HOW_RE: Final = re.compile(r"^(stage|join|rekey|peer|endpoint|rollback): (.+)$", re.M)
OBF_KEYS: Final = ("JC", "JMIN", "JMAX", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4")
# что скрипт читает из окружения и что называет агент: ключ → форма значения
FORMS: Final[Mapping[str, R.Form]] = {
    "PAIR_IF": R.ifname,              # имя интерфейса линка пары
    "PAIR_CIDR": R.link_net,          # /30 линка пары
    "PAIR_PORT": R.port,              # свой ListenPort
    "PAIR_ID": R.ident,               # id приглашения — в штамп конфига
    "PAIR_PRIV": R.wgkey,             # закрытый ключ своей стороны (принявший)
    "PAIR_PEER_PUB": R.wgkey,         # открытый ключ второй стороны
    "PAIR_PSK": R.wgkey,              # общий ключ после кода
    "PAIR_ENDPOINT": R.endpoint,      # адрес второго сервера: хост:порт
    **{key: R.obf for key in OBF_KEYS},
}
# что режимы с новыми ключами отдают агенту из вывода: ключ → форма значения
VALUES: Final[Mapping[str, R.Form]] = {
    "PAIR_VPS_PUB": R.wgkey, "PAIR_PEER_PUB": R.wgkey, "PAIR_PEER_PRIV": R.wgkey, "PAIR_PSK": R.wgkey,
    **{key: R.obf for key in OBF_KEYS},
}
_VALUE_LINE: Final = re.compile(r"^([A-Z][A-Z0-9_]{0,31})=(\S+)$", re.M)


class Pair:
    def __init__(self, host: Host, *, scripts: str | None, conf_dir: str) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        `unavailable`. `conf_dir` — каталог конфигов AWG: скрипту — `CONF_DIR`."""
        self._host: Final = host
        self._scripts: Final = scripts
        self._conf_dir: Final = conf_dir
        self._gate: Final = Gate("link.pair", R.LOCK_WAIT_S)     # два прогона скрипта линка пары разом не идут

    def run(self, mode: str, env: tuple[EnvLine, ...]) -> PairScript:
        named = R.env_of(((ln.key, ln.value) for ln in env), FORMS)
        got, done = R.run(self._host, self._scripts, SCRIPT, mode, {**named, "CONF_DIR": self._conf_dir},
                          self._gate, HOW_RE)
        # значения — из вывода до чистки и только у удавшегося прогона: отказ на полпути ключей не отдаёт
        values = _values(done.out) if done is not None and got.ok else ()
        return PairScript(got.ok, got.how, got.out, values)


def _values(out: str) -> tuple[EnvLine, ...]:
    found: dict[str, str] = {}
    for m in _VALUE_LINE.finditer(out):
        form = VALUES.get(m.group(1))
        if form is not None and form(m.group(2)):
            found[m.group(1)] = m.group(2)            # повтор ключа — последнее значение
    return tuple(EnvLine(key, value) for key, value in found.items())
