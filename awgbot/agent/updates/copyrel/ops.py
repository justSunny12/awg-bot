"""ops.py — переход на выпуск копии: операции договора над прежним слоем.

План — прежним путём (тот же запрос к GitHub, тот же кэш метаданных проверки
обновлений), ответ типом договора; отказ — `failed{why}` кодом, с данными там,
где договор их называет (`other_generation`: `generation`, `here`;
`up_requires`: `requires`). Скачивание берёт выпуск из плана, а не спрашивает
GitHub заново; подпись — текстом файла рядом с архивом, тем же переводом, что
у установки ступени. Набор после восстановления — дело основы на её хосте:
гостевой экземпляр получает `failed{guest}` до тела.
"""
from __future__ import annotations

from typing import Any, Final, Literal, cast

from awgbot.agent.updates.copyrel._ports import Ports, Refused
from awgbot.agent.updates.fleet._contract import release_ref
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.model import GUEST, Digest, Fetched, ReleasePlan, Tag
from awgbot.agent.updates.self.install import sig_text
from awgbot.proto.errors import ApiError

__all__ = ["CopyRelease", "Ports", "Refused"]

_DETAIL_MAX: Final = 300                 # причина снятия выпуска — в предел поля договора


class CopyRelease:
    def __init__(self, *, ports: Ports) -> None:
        self.p: Final = ports

    def release_plan(self, version: Tag, digest: Digest) -> ReleasePlan:
        out, why, data = self.p.restore.plan(version, digest)
        if why:
            raise ApiError("failed", {"why": why, **data})
        rel: Any = out.get("release")
        return ReleasePlan(kind=cast(Literal["same", "up", "down"], str(out["kind"])),
                           tag=str(out["tag"]), version=str(out["version"]), installed=str(out["from"]),
                           digest=str(out["digest"]), withdrawn=str(out.get("withdrawn") or "")[:_DETAIL_MAX],
                           release=None if rel is None else release_ref(rel))

    def release_fetch(self, plan: ReleasePlan) -> Fetched:
        ref = plan.release
        rel = None if ref is None else Release(tag=ref.tag, version=parse_version(ref.tag) or (), body="",
                                               asset_url=ref.asset_url, sha256=ref.sha256, sig_url=ref.sig_url)
        try:
            path = self.p.restore.fetch(rel, plan.version)
            sig = self.p.restore.sig(path)
        except Refused as e:
            raise ApiError("failed", {"why": e.why}) from None
        return Fetched(path=path, sig=sig_text(sig))

    def after_restore(self, version: Tag) -> None:
        if self.p.restore.guest():
            raise ApiError("failed", {"why": GUEST})
        self.p.restore.after_restore(version)
