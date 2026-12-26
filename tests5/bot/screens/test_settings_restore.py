"""Восстановление из присланной копии — эталоны на стенде над собранной ролью сервера: вопрос с планом слоем над
«💾 Бэкапы», «♻️ Восстановить», «Отмена», отказы на файл и отчёт после восстановления со снимком не вставших устройств.

Копию основного случая снимает сам сервер стенда (`world_copies.copy`): человек присылает настоящую шифрованную копию,
агент её осматривает и откладывает, запуск уходит службе хоста стенда. Планы, которых на одном сервере стенда не
собрать (шлюзы по каждому случаю, другой адрес, новый и чужой сервер, нечитаемая база, 15 шлюзов), и отказы по метке
копии (старая версия, промежуточная сборка, другой администратор) — ответом `backups.inspect` на границе агента:
осмотр подменён планом и отказом договора, бот и всё под ним — настоящие. Шлюзы такого плана в мире стенда не заведены.
Итог восстановления — маркер и шаг старта роли, как после перезапуска (`world_copies.restored`).

Цена ошибки: вопрос с длинным планом не уходит в Telegram, и восстановить из чата нельзя; кнопка восстанавливает не
тот файл; открытый архив с ключами остаётся в истории чата; отчёт теряет устройства, которые не встали.
"""
from __future__ import annotations

import io
import itertools
import os
import tarfile
from typing import Any

import pytest

from awgbot.agent.backups import _inspect
from awgbot.agent.backups.model import Inspection, RestorePlan, SlotPlan
from awgbot.agent.people import api as people_api
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import restore as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.store import snaps
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Fingerprint
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_copies as C
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit.host_copy import CopyHost
from tests5.bot.screens.kit.shots import Shot, WorldFn, call, file, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings_backup import HERE, _set

NAME = "awg-bot-backup-main-20261005_140000.tgz.enc"
# отпечаток присланного файла: байты настоящей копии от прогона к прогону разные (соль, ключи устройств), а эталон
# держит данные кнопок вопроса — осмотр называет файл этим отпечатком и откладывает под ним же
FP = "0123456789ab"
AT = "2026-09-05T11:00:00+00:00"                 # момент копии подменённого осмотра: до «сейчас» мира
HOST, OLD = "vpn.example.org", "old.example.org"


def _plain() -> bytes:
    """Открытый архив `tar.gz` под именем копии: так выглядит копия, снятая без шифрования."""
    out, body = io.BytesIO(), b"DUMMY: 1\n"
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        info = tarfile.TarInfo("agent/app.yaml")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


def held(sent: C.Sent | None = None) -> WorldFn:
    """Установка с людьми и ключевой фразой; `sent` — сервер снял копию, её пришлёт администратор."""
    async def build(w: World) -> None:
        CopyHost().plug(w.agent.host)
        await A.people(w)
        await _set(w, phrase=True, box=False, conf={})
        if sent is not None:
            await C.copy(w, sent)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def _answer(sid: str) -> str:
    """Кнопка вопроса о присланном файле — с его отпечатком."""
    return SetCB(sec=sections.BACKUPS, act="do", key=sid, val=FP).pack()


def _shot(sid: str, steps: tuple, world: WorldFn, ready: tuple = HERE, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


COPY = C.Sent()
SENT = file(NAME, COPY)
ASKED = (*HERE, SENT)
FAKE = file(NAME, b"DUMMY-sealed-copy")


def _slot(n: int, case: str, name: str, label: str = "") -> SlotPlan:
    return SlotPlan(slot=n, case=case, name=name, label=label, link_if=f"awg-gw{n}")  # type: ignore[arg-type]


def _plan(line: str = "same", slots: tuple[SlotPlan, ...] = (), *, empty: bool = False, host_copy: str = HOST,
          host_cur: str = HOST, **kw: Any) -> Inspection:
    plan = RestorePlan(line=line, empty=empty, slots=list(slots),  # type: ignore[arg-type] — линия плана строкой
                       replaced_profiles=kw.get("profiles", 0), replaced_devices=kw.get("devices", 0), expired_now=kw.get("expired", 0), host_copy=host_copy,
                       host_cur=host_cur, first_slot_back=kw.get("first", False), version=VERSION, created_at=AT)
    return Inspection(fp=Fingerprint(FP), created_at=AT, plan=plan)


CASES = ("rekeyed", "device", "removed", "added", "twin", "same")
NAS, PI4 = _slot(1, "same", "NASPi"), _slot(2, "rekeyed", "Pi4", "дача")
# подменённый осмотр: план или отказ договора `failed{why}`
INSPECTED: dict[str, Inspection | ApiError] = {
    "adm.restore.slots": _plan(slots=(NAS, PI4, _slot(3, "device", "Pi3"), _slot(4, "removed", "Шлюз 4"),
                                      _slot(5, "added", "Pi5"), _slot(6, "twin", "Pi6"))),
    "adm.restore.host": _plan(slots=(NAS,), host_copy=OLD),
    "adm.restore.clean": _plan("clean", (_slot(1, "restored", "NASPi"), _slot(2, "restored", "Pi4", "дача")),
                               empty=True, host_copy="", expired=3),
    "adm.restore.clean.same_host": _plan("clean", (_slot(1, "restored", "NASPi"),), empty=True),
    "adm.restore.unreadable": _plan("unreadable", (NAS, _slot(2, "same", "Pi4", "дача")), first=True),
    "adm.restore.foreign": _plan("foreign", (_slot(1, "added", "NASPi"), _slot(2, "removed", "Pi4")),
                                 profiles=12, devices=31),
    "adm.restore.many": _plan(slots=tuple(_slot(n, CASES[(n - 1) % len(CASES)], f"Шлюз с длинным именем {n}",
                                                f"подпись места номер {n}") for n in range(1, 16)),
                              host_copy="old-server-name.example.org", host_cur="new-server-name.example.org"),
    # выпуски — против линии стенда (`kit/agent.LINE`): старая копия ниже её, прочие — установленный выпуск
    "adm.restore.old": ApiError("failed", {"why": "too_old", "version": "0.9.0"}),
    "adm.restore.newer": ApiError("failed", {"why": "build_copy", "version": VERSION}),
    "adm.restore.admin": ApiError("failed", {"why": "other_admin", "version": VERSION}),
}


def _inspected(got: Inspection | ApiError) -> Any:
    def inspect(ctx: Any, blob: int, filename: str, phrase: str | None = None) -> Inspection:
        os.close(blob)                               # дескриптор закрывает осмотр и при отказе
        if isinstance(got, ApiError):
            raise got
        return got
    return inspect


async def lost(w: World) -> None:
    """Восстановление прошло, а восемь устройств не встали: их адреса уже у устройств шлюза."""
    ids = [(await w.wire(w.admin, people_api.Api, "people", "create", f"Профиль <{n}>", 3, None)).id for n in range(8)]
    await C.restored(w, "2026-09-01T03:00:00+05:00", [
        {"device": f"Телефон {n}", "profile": f"Профиль <{n}>", "address": f"10.8.1.{50 + n}/32", "profile_id": pid}
        for n, pid in enumerate(ids)])


REPORT = call("отчёт восстановления", lost)
SHOTS = (
    _shot("adm.restore", (SENT,), held(COPY), title="присланная копия этого сервера: вопрос слоем над «💾 Бэкапы»"),
    _shot("adm.restore.yes", (press(_answer(kb.RESTORE)),), held(COPY), ASKED),
    _shot("adm.restore.drop", (press(_answer(kb.DROP)),), held(COPY), ASKED),
    _shot("adm.restore.junk", (file("photos.tgz", b"DUMMY"),), held()),
    _shot("adm.restore.open", (file(NAME, _plain()),), held()),
    *(_shot(sid, (FAKE,), held()) for sid in INSPECTED),
    _shot("adm.snap.restore", (REPORT,), held(), (start(""),)),
    _shot("adm.snap.restore.open", (start("list-snap-snapkey001-n"),), held(), (start(""), REPORT)),
)
# восстановление выпуск не меняет (копия с выпуска новее — отказ «сначала обнови»): ни скачивания выпуска с GitHub,
# ни сверки его sha256, ни предупреждения о снятом выпуске; копий шлюза прежних версий у 5.0.0 нет — копия одна, сервера
REMOVED = {
    "adm.restore.gw",
    "adm.restore.release.digest", "adm.restore.release.down", "adm.restore.release.fetch", "adm.restore.release.github",
    "adm.restore.release.none", "adm.restore.release.up", "adm.restore.release.withdrawn", "adm.restore.release.yes",
}


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_restore_is_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    monkeypatch.setattr(_inspect, "fingerprint", lambda raw: FP)
    if shot.id in INSPECTED:
        monkeypatch.setattr(_inspect, "inspect", _inspected(INSPECTED[shot.id]))
    n = itertools.count(1)                       # ключи снимков по порядку: случайный эталон не зафиксировал бы
    monkeypatch.setattr(snaps, "new_key", lambda: f"snapkey{next(n):03d}")
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
