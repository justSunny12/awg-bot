"""blocks.py — часть пакета awg (см. __init__): блокировка трафика пира и снятие
прежних ворот SSH (цепочка AWGBOT_SSH, PostUp-страж).

Блокировки исполняет core (`core/fw`): там это набор адресов в своей таблице
nftables, который ставится целиком и одной операцией ядра. Здесь — прежние
функции по одному адресу поверх него: прочитать принятый список, поправить,
отдать следующим поколением. Замок процесса держит «прочитал — поправил —
отдал» одним шагом; если список сдвинул кто-то ещё (`stale`) — шаг повторяется.

Гостевой экземпляр (`config.GUEST`) к core хоста не ходит: его блокировки —
правила в сетевом пространстве зоны (`blocks_zone.py`).
"""
from __future__ import annotations

import threading
from typing import Callable

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.infra import coreclient
from awgbot.proto.errors import RemoteError

from . import blocks_zone as zone
from .common import AwgError, refused

_LOCK = threading.Lock()                      # «прочитал список — поправил — отдал» — одним шагом на процесс
_STALE_TRIES = 3                              # столько раз шаг повторяется, если список сдвинули между чтением и записью


# ─────────────────────────────────────────────────────────────────────────────
# Блокировка трафика пира (механика истечения) — через core
# ─────────────────────────────────────────────────────────────────────────────

def _change(what: str, edit: Callable[[set[str]], set[str]]) -> None:
    fw = coreclient.fw()
    with _LOCK:
        try:
            for _ in range(_STALE_TRIES):
                image = fw.drop_get()
                have = {str(a) for a in image.addrs}
                want = edit(set(have))
                if want == have and image.gen > 0:
                    return                    # список уже такой; расхождение ядра с ним core чинит сам
                # поколение 0 — принятого списка у core ещё нет: команда идёт всё равно. Она заставит
                # core принять прежние правила iptables (если те не принялись на старте) — ответ
                # `stale`, и следующий круг правит уже принятый список
                try:
                    fw.drop_put(tuple(sorted(want)), image.gen + 1)
                    return
                except RemoteError as e:
                    if e.name != "stale":
                        raise
        except RemoteError as e:
            raise refused(what, e) from None
    raise AwgError(f"{what}: список блокировок меняется быстрее, чем удаётся его поправить")


def block_ip(ip: str) -> None:
    """Адрес — в список заблокированных. Идемпотентно."""
    if config.GUEST:
        return zone.block_ip(ip)
    pkg._validate_ip(ip)
    _change(f"блокировка {ip}", lambda addrs: addrs | {ip})


def unblock_ip(ip: str) -> None:
    """Адрес — из списка заблокированных. Идемпотентно."""
    if config.GUEST:
        return zone.unblock_ip(ip)
    pkg._validate_ip(ip)
    _change(f"снятие блокировки {ip}", lambda addrs: addrs - {ip})


def blocked_ip_counts() -> dict[str, int]:
    """Адреса, заблокированные в ядре сейчас. Число при адресе осталось от
    правил iptables, где бывали дубли; в наборе адрес один."""
    if config.GUEST:
        return zone.blocked_ip_counts()
    try:
        return {str(a): 1 for a in coreclient.fw().drop_live()}
    except RemoteError as e:
        raise refused("чтение блокировок", e) from None


def blocked_ips() -> set[str]:
    """Все адреса, заблокированные в ядре сейчас."""
    return set(pkg.blocked_ip_counts())


def is_blocked(ip: str) -> bool:
    """Заблокирован ли адрес в ядре сейчас."""
    if config.GUEST:
        return zone.is_blocked(ip)
    pkg._validate_ip(ip)
    return ip in pkg.blocked_ip_counts()


# ─────────────────────────────────────────────────────────────────────────────
# SSH-к-хосту из туннеля — теперь ЕДИНСТВЕННАЯ точка: nft-таблица awg_bot_guard
# (awgbot/infra/nftguard/). Здесь осталось только снятие старых ворот: цепочки
# iptables AWGBOT_SSH с джампами и PostUp-стража в conf интерфейсов. Оба
# слоя дублировали то, что таблица держит с загрузки, и мешали разбору отказов.
# Само снятие исполняет core: процессов и правки файлов здесь нет.
# ─────────────────────────────────────────────────────────────────────────────
_LEGACY_SSH_CHAIN = "AWGBOT_SSH"


def gated_ifaces() -> list[str]:
    """Интерфейсы, через которые до хоста дотягивается трафик из туннеля.

    Их два в окне переезда, и оба обязаны фигурировать ВЕЗДЕ, где строится
    SSH-фильтр: и в целях, и в самих правилах. Разойдись эти два списка — и
    получается ровно то, что уже случалось с маркировкой: половина механизма
    знает про переезд, половина нет, а отказ выглядит необъяснимо («у меня
    просто перестал работать SSH»).
    """
    names = [config.AWG_INTERFACE]
    if config.MIGRATION_INTERFACE and config.MIGRATION_INTERFACE not in names:
        names.append(config.MIGRATION_INTERFACE)
    return names




def remove_legacy_ssh_gate() -> bool:
    """Снести прежний пер-пирный фильтр: PostUp-строки с AWGBOT_SSH в conf
    каждого интерфейса и цепочку AWGBOT_SSH с её джампами из INPUT/FORWARD.
    Идемпотентно; True — что-то действительно снято.

    Исполняет core, двумя командами: строки стража из конфига снимает модуль
    интерфейсов (`iface.postup_drop`, прежний текст — рядом, `.bak`), цепочку
    с переходами — модуль файервола (`fw.legacy_gate_drop`). Отказ любой из
    них — `AwgError`: «не снято» — не «снимать нечего», вызывающий повторит
    на следующем старте (занятый замок xtables — тоже отказ, а не «цепочки
    нет»). Гостевому экземпляру файервол хоста не принадлежит."""
    if config.GUEST:
        raise AwgError("прежние ворота SSH: гостевой экземпляр файерволом хоста не управляет")
    changed = False
    try:
        for iface in pkg.gated_ifaces():
            # для вотчдога это наша запись — под тем же замком, что правка пиров
            with pkg.mutation_lock, pkg.writing():
                try:
                    changed = bool(coreclient.iface().postup_drop(iface, _LEGACY_SSH_CHAIN)) or changed
                except RemoteError as e:
                    if e.name == "invalid" and e.data.get("path") == "iface" and e.data.get("why") == "unknown":
                        continue                  # интерфейса переезда может не быть
                    raise
        changed = bool(coreclient.fw().legacy_gate_drop()) or changed
    except RemoteError as e:
        raise refused("снятие прежних ворот SSH", e) from None
    except ValueError as e:                       # имя интерфейса не по договору — до core не дошло
        raise AwgError(f"снятие прежних ворот SSH: {e}") from None
    return changed
