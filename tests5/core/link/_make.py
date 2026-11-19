"""Догадки тестов модуля `link` — всё, чего договор не называет, а тестам нужно, в одном месте.

Договор называет действие и его данные типами, а режим скрипта, имена переменных окружения и
строки итога называет «закрытым службы хоста». Тесты поэтому не сверяют режимы и имена
переменных: подставной скрипт отвечает строками итога и причины в форме, которую договор
называет (`имя: слово` — итог; `ОШИБКА[код]: слова` в stderr — причина; `ВНИМАНИЕ[код]: …` —
предупреждение; значения ключей пары — строки `PAIR_*=` и `JC=`…`H4=`), а тест сверяет исход
`Ran`, отказ операции и то, что ключи ушли окружением, а не аргументами.

Догадки (сверить на стыке):
- имена скриптов поставки — по их нынешним файлам в `install/`: линк слота —
  `routing-link-setup.sh`, линк пары — `reserve-pair-setup.sh`, обвязка шлюза —
  `routing-gw-setup.sh`, линк шлюза к резерву — `reserve-gw-setup.sh`; белый список
  `gw-wg-allow.list` лежит в каталоге скриптов (кладётся копией файла поставки);
- строки итога: слот — `join: staged|reverted|dropped|nothing`, `rekey: staged|committed|…`;
  пара — `stage: ok`, `join: ok`, `peer: set`, `endpoint: set`, `rekey: staged|committed|dropped`,
  `rollback: ok`; шлюз — `link: unchanged|syncconf|restarted`, `uplink: unchanged|installed`,
  `uplink: committed|reverted|unchanged`, `join: linked`; резерв — `up: ok|same`, `open: …`,
  `close: ok`, `down: ok`, `remove: ok`, `reassert: ok`, `tg: on|off|…`;
- файлы шлюза: юнит обвязки `/etc/systemd/system/awg-link-gw.service` строками
  `Environment=КЛЮЧ=значение` (ключи — `GwEnvKey` заглавными), итог обвязки
  `/etc/awg-gw/gateway.status` строками `КЛЮЧ=значение`, метка выпуска `/etc/awg-gw/issued_at`;
- конфиги линка пары — `<каталог AWG>/<iface>.conf`, новые ключи — `<iface>.conf.next`; штамп
  приглашения — первая строка `# awg-bot: пара <id>` (так его пишет скрипт пары; штамп
  `# awg-bot: сопряжение <id>` — у линка слота);
- шлюзовая сторона линка слота — `/root/gw-<iface>.conf` (новые ключи — `….conf.next`);
- замок прогона и замок обвязки: ожидание 5 с идёт в масштабе `AWG_CORE_TIME_SCALE`;
- интерфейс линка шлюза к резерву — `awgrsv` (как у скрипта линка; счётчики — со слов `awg`
  подставного ядра `iface`), файл состояния — `/var/lib/awg-gw/rsv.status` строками `open=`,
  `src=`, `admins=`, `tg=`, конфиг — `/etc/awg-gw/awgrsv.conf`;
- стоящие конфиги шлюза: линк — `<каталог AWG>/<LINK_IF юнита или awglink>.conf`, аплинк —
  `<каталог AWG>/<UPLINK_IF итога обвязки>.conf`; итог его не назвал — интерфейс ядра с тем же
  хостом Endpoint, что у линка (`awg show <if> endpoints`), иначе единственный, кроме линка и
  `awgrsv` (`awg show interfaces`); не узнать — `awg0`;
- `gw_reassert` берёт причину отказа из `LAN_ERROR` файла итога обвязки;
  линк слота — имя `awglink<N>`; `slot_ping` зовёт `ping` с адресом второй стороны и читает
  строки `time=<мс> ms`;
- `gw_reassert` перезапускает юнит обвязки `systemctl restart …`; значения, которые служба хоста
  даёт скрипту (адреса, порты, источники, имя юнита части бота), ищутся в его окружении или
  аргументах — какие имена, тест не сверяет.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Sequence

from awgbot.core.link.model import Conf, ConfLine, Obf, PairLink, SlotLink

from tests5.kit.core.system import AWG_DIR, SCRIPTS

REPO = Path(__file__).resolve().parents[3]
SLOT = "routing-link-setup.sh"
PAIR = "reserve-pair-setup.sh"
GW = "routing-gw-setup.sh"
RSV = "reserve-gw-setup.sh"
SCRIPTS_ALL = (SLOT, PAIR, GW, RSV)
UNIT = "/etc/systemd/system/awg-link-gw.service"
GW_STATUS = "/etc/awg-gw/gateway.status"
ISSUED = "/etc/awg-gw/issued_at"
JOIN = "0123456789abcdef"
STAMP_LINE = f"# awg-bot: пара {JOIN}\n"
RSV_IF = "awgrsv"
RSV_CONF = "/etc/awg-gw/awgrsv.conf"
RSV_STATE = "/var/lib/awg-gw/rsv.status"


def keys(n: int) -> str:
    """Ключ-заглушка, собранный в коде (форма ключа, не ключ)."""
    import base64
    return base64.b64encode(bytes([n]) * 32).decode()


PRIV = keys(0x51)
PEER_PRIV = keys(0x52)
PSK = keys(0x53)
PUB = keys(0x54)
PEER_PUB = keys(0x55)
SECRETS = (PRIV, PEER_PRIV, PSK)

OBF = Obf(jc="4", jmin="40", jmax="70", s1="15", s2="30", s3="0", s4="0", h1="101", h2="202", h3="303", h4="404")


def install(system: Any, *names: str) -> None:
    """Скрипты поставки (подставные) и белый список в каталоге скриптов."""
    for name in names or SCRIPTS_ALL:
        system.script(name)
    real = system.path(f"{SCRIPTS}/gw-wg-allow.list")
    shutil.copyfile(REPO / "install/gw-wg-allow.list", real)


def answer(system: Any, name: str, out: str = "", err: str = "", code: int = 0, **kw: Any) -> None:
    system.program(name, out=out, err=err, code=code, install=False, **kw)


def slot(iface: str = "awglink1") -> SlotLink:
    return SlotLink(iface=iface, port=51001, net="198.51.100.0/30", endpoint_host="203.0.113.1", keepalive="25")


def pair(iface: str = "awgpair0", pair_id: str | None = JOIN) -> PairLink:
    return PairLink(iface=iface, net="198.51.100.4/30", port=51010, pair_id=pair_id)


def conf(kind: str = "link", *, extra: Sequence[tuple[str, int, str, str]] = (), stamp: str = "") -> Conf:
    lines = [ConfLine("Interface", 0, "PrivateKey", PRIV), ConfLine("Interface", 0, "Address", "198.51.100.2/30"),
             ConfLine("Peer", 0, "PublicKey", PEER_PUB), ConfLine("Peer", 0, "AllowedIPs", "198.51.100.1/32"),
             ConfLine("Peer", 0, "Endpoint", "203.0.113.1:51001")]
    if kind == "uplink":
        lines.append(ConfLine("Interface", 0, "Table", "off"))
    lines += [ConfLine(s, i, k, v) for s, i, k, v in extra]       # type: ignore[arg-type]
    return Conf(kind=kind, lines=tuple(lines), stamp=stamp)        # type: ignore[arg-type]


def pair_out(*, psk: bool) -> str:
    """Строки значений ключей скрипта пары (до чистки службой хоста)."""
    out = (f"PAIR_VPS_PUB={PUB}\nPAIR_VPS_PRIV={PRIV}\nPAIR_PEER_PUB={PEER_PUB}\nPAIR_PEER_PRIV={PEER_PRIV}\n"
           + (f"PAIR_PSK={PSK}\n" if psk else ""))
    out += "".join(f"{k.upper()}={getattr(OBF, k)}\n" for k in ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4",
                                                                 "h1", "h2", "h3", "h4"))
    return out


def pair_conf(*, stamp: bool = True, endpoint: str | None = "203.0.113.20:51010", psk: bool = True) -> str:
    return ((STAMP_LINE if stamp else "") + f"[Interface]\nPrivateKey = {PRIV}\nAddress = 198.51.100.5/30\n"
            f"ListenPort = 51010\nTable = off\n\n[Peer]\nPublicKey = {PEER_PUB}\n"
            + (f"PresharedKey = {PSK}\n" if psk else "") + "AllowedIPs = 198.51.100.6/32\n"
            + (f"Endpoint = {endpoint}\n" if endpoint else ""))


def secrets_absent(value: Any) -> None:
    text = repr(value)
    for s in SECRETS:
        assert s not in text, f"ключ ушёл из службы хоста: …{text[max(0, text.find(s) - 40):text.find(s) + 50]}…"


def no_secret_in_args(system: Any) -> None:
    for c in system.calls():
        joined = " ".join(c.argv)
        assert not any(s in joined for s in SECRETS), f"ключ в аргументах {c.prog}: {c.argv}"


def env_values(call: Any) -> str:
    return "\n".join(f"{k}={v}" for k, v in call.env.items())


def pair_path(iface: str = "awgpair0", stage: str = "live") -> str:
    """Конфиг линка пары (или его новые ключи) — путь хоста."""
    return f"{AWG_DIR}/{iface}.conf" + (".next" if stage == "next" else "")


def gw_status(**fields: str) -> str:
    """Файл итога обвязки шлюза: строки `КЛЮЧ=значение`."""
    return "".join(f"{k}={v}\n" for k, v in fields.items())


def unit_text(env: dict[str, str]) -> str:
    """Юнит обвязки шлюза со строками окружения."""
    lines = "".join(f"Environment={k}={v}\n" for k, v in env.items())
    return ("[Unit]\nDescription=awg link gw\n\n[Service]\nType=oneshot\nRemainAfterExit=yes\n" + lines
            + "ExecStart=/usr/local/sbin/routing-gw-setup.sh\n\n[Install]\nWantedBy=multi-user.target\n")
