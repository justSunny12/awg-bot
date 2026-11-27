"""Подставной GitHub за `awgbot.common.net4.urlopen` — часть стенда updates (догадки о форме — в шапке `_make.py`)."""
from __future__ import annotations

import email.message
import hashlib
import io
import json
import urllib.error
from dataclasses import dataclass
from typing import Any

from awgbot.agent.updates import model as updates_model
from awgbot.agent.updates.github import meta as release_meta
from awgbot.common import net4
from awgbot.proto import release

LINE = release.LINE
REPO = str(updates_model.REPO.default)
ASSET = str(updates_model.ASSET.default)
META = str(updates_model.META_ASSET.default)


# ── GitHub за `net4.urlopen` ─────────────────────────────────────────────────

class _Resp(io.BytesIO):
    def __init__(self, url: str, body: bytes) -> None:
        super().__init__(body)
        self.url = url
        self.status = self.code = 200
        self.headers = email.message.Message()

    def getheader(self, name: str, default: Any = None) -> Any:
        return self.headers.get(name, default)

    def geturl(self) -> str:
        return self.url

    def info(self) -> Any:
        return self.headers

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *a: Any) -> bool:
        return False


@dataclass
class Asked:
    url: str
    accept: str
    timeout: float | None


def archive_of(tag: str) -> bytes:
    return f"DUMMY-archive-{tag}".encode()


def sha_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class GitHub:
    """Выпуски репозитория `repo` по API GitHub. `add(...)` — выпуск; `down = True` — GitHub не отвечает (HTTP
    503 на любой запрос); `asked` — запросы по порядку."""

    def __init__(self, repo: str = REPO) -> None:
        self.repo = repo
        self.releases: list[dict[str, Any]] = []
        self.blobs: dict[str, bytes] = {}
        self.asked: list[Asked] = []
        self.down = False
        self._n = 0

    def _asset(self, tag: str, name: str, data: bytes, digest: str | None) -> dict[str, Any]:
        self._n += 1
        api = f"https://api.github.com/repos/{self.repo}/releases/assets/{self._n}"
        web = f"https://github.com/{self.repo}/releases/download/{tag}/{name}"
        self.blobs[api] = self.blobs[web] = data
        return {"name": name, "url": api, "browser_download_url": web, "size": len(data),
                "digest": digest if digest is not None else "sha256:" + sha_of(data)}

    def add(self, version: str, *, line: str | None = LINE, gen: int = 1, requires: str = "",
            gw_requires: str | None = "", body: str = "", draft: bool = False, prerelease: bool = False,
            meta: bool | bytes = True, sig: bool = True, archive: bytes | None = None,
            digest: str | None = None, schema: int = release_meta.SCHEMA) -> str:
        """Выпуск `v<version>`; `schema` — номер формы описания; `line=None` — описание без `compat_floor`; `gw_requires=None` — выпуск не для
        шлюзов; `meta=False` — без описания, байты — описание как есть (битое). Ответ — тег."""
        tag = "v" + version
        data = archive if archive is not None else archive_of(tag)
        assets = [self._asset(tag, ASSET, data, digest)]
        if sig:
            assets.append(self._asset(tag, ASSET + ".sig", f"DUMMY-sig-{tag}".encode(), None))
        if meta is not False:
            if isinstance(meta, bytes):
                blob = meta
            else:
                roles: dict[str, Any] = {"main": {"requires": requires or "0.0.0"}}
                if gw_requires is not None:
                    roles["gw"] = {"requires": gw_requires or "0.0.0"}
                doc: dict[str, Any] = {"schema": schema, "version": version, "awg_gen": gen, "roles": roles}
                if line is not None:
                    doc["compat_floor"] = line
                blob = json.dumps(doc).encode()
            assets.append(self._asset(tag, META, blob, None))
        self.releases.append({"tag_name": tag, "name": tag, "body": body or f"DUMMY changes {tag}", "draft": draft,
                              "prerelease": prerelease, "assets": assets})
        return tag

    # подмена `net4.urlopen`
    def urlopen(self, req: Any, timeout: float | None = net4.TIMEOUT_S, data: bytes | None = None) -> Any:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        accept = req.get_header("Accept", "") if hasattr(req, "get_header") else ""
        self.asked.append(Asked(url, accept or "", timeout))
        if self.down:
            raise urllib.error.HTTPError(url, 503, "DUMMY unavailable", email.message.Message(), None)
        if url in self.blobs:
            return _Resp(url, self.blobs[url])
        if f"/repos/{self.repo}/releases" in url:
            return _Resp(url, json.dumps(list(reversed(self.releases))).encode())
        raise urllib.error.HTTPError(url, 404, "DUMMY not found", email.message.Message(), None)

    def downloads(self) -> list[str]:
        """Запросы архивов и подписей (не списка и не описаний)."""
        return [a.url for a in self.asked if a.url in self.blobs and not self._is_meta(a.url)]

    def _is_meta(self, url: str) -> bool:
        return any(x["url"] == url or x["browser_download_url"] == url
                   for r in self.releases for x in r["assets"] if x["name"] == META)


__all__ = ["Asked", "GitHub", "archive_of", "sha_of"]
