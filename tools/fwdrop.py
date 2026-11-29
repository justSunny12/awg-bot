"""
tools/fwdrop.py — запрет на закрытые устройства восстановленной базы у службы хоста:
`python -m tools.fwdrop --merge <итог слияния> --sock <сокет службы хоста>`.

Зовёт только сценарий восстановления (`awg-bot restore --yes`, root), пока агент стоит: после старта
службы хоста и до подъёма интерфейсов с новыми конфигами. Адреса — поле `blocked` итога слияния
(`restore-merge.json`); список ставится целиком поколением, следующим за принятым, — агент на своём
старте поставит своё следующее. Коды: 0 — список принят (или уже стоял); 1 — служба хоста отказала;
2 — итог слияния не прочитан или аргументы не те; 3 — служба хоста не ответила за срок.
"""
from __future__ import annotations

import json
import sys
import time
from typing import Any, Callable, Final, Sequence, cast

from awgbot.core.fw import api as fw_api
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.sync import SyncClient
from awgbot.proto.types import Addr4

PART: Final = "cli"
VIA: Final = "core"
MERGE_MAX: Final = 4 << 20                 # байт итога слияния: 65 536 адресов — меньше мегабайта
WAIT_S: Final = 30.0                       # служба хоста только что запущена: сокет появляется не сразу
STEP_S: Final = 0.5
_ABSENT: Final = frozenset({"connect", "closing"})


class Bad(Exception):
    """Итог слияния не по форме."""


def blocked(raw: bytes) -> tuple[Addr4, ...]:
    """Закрытые адреса из итога слияния — без повторов и по порядку; не по форме — `Bad`."""
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise Bad("json") from None
    got = doc.get("blocked") if isinstance(doc, dict) else None
    if not isinstance(got, list) or not all(isinstance(a, str) for a in got):
        raise Bad("blocked")
    return tuple(Addr4(a) for a in sorted(set(got)))


def put(fw: fw_api.Api, addrs: tuple[Addr4, ...]) -> None:
    """Список целиком поколением после принятого. `stale` — поколение сменилось между чтением и
    записью (служба хоста на старте ставит своё принятое): прочесть ещё раз и повторить один раз."""
    for last in (False, True):
        gen = int(fw.drop_get().gen) + 1
        try:
            fw.drop_put(addrs, gen)
            return
        except RemoteError as e:
            if e.name != "stale" or last:
                raise


def _absent(e: RemoteError) -> bool:
    return e.name == "unavailable" and e.data.get("why") in _ABSENT


def run(addrs: tuple[Addr4, ...], connect: Callable[[], Any], *, wait_s: float = WAIT_S,
        sleep: Callable[[float], None] = time.sleep, now: Callable[[], float] = time.monotonic) -> int:
    """Постановка с ожиданием сокета службы хоста; ответ — код выхода."""
    until = now() + wait_s
    while True:
        client = connect()
        try:
            put(cast(fw_api.Api, remote(cast("type[Any]", fw_api.Api), "fw", client)), addrs)
            return 0
        except RemoteError as e:
            if not _absent(e) and e.name != "timeout":
                print(f"[awg-bot fwdrop] служба хоста отказала: {e.name} {e.data.get('why') or ''}".rstrip(),
                      file=sys.stderr)
                return 1
            if now() >= until:
                print("[awg-bot fwdrop] служба хоста не ответила", file=sys.stderr)
                return 3
        finally:
            client.close()
        sleep(STEP_S)


def _args(argv: Sequence[str]) -> tuple[str, str]:
    pairs = dict(zip(argv[::2], argv[1::2]))
    if len(argv) != 4 or set(pairs) != {"--merge", "--sock"}:
        raise ValueError("usage: python -m tools.fwdrop --merge <файл> --sock <сокет>")
    return pairs["--merge"], pairs["--sock"]


def main(argv: Sequence[str] | None = None) -> int:
    try:
        merge, sock = _args(sys.argv[1:] if argv is None else argv)
        with open(merge, "rb") as f:
            addrs = blocked(f.read(MERGE_MAX + 1))
    except (ValueError, OSError, Bad) as e:
        print(f"[awg-bot fwdrop] {e}", file=sys.stderr)
        return 2
    return run(addrs, lambda: SyncClient(sock, part=PART, via=VIA))


if __name__ == "__main__":
    sys.exit(main())
