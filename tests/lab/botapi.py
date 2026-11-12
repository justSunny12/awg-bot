"""
botapi.py — макет Bot API Telegram для стенда: несколько ботов, очередь
обновлений с подтверждениями, опрос и вебхук, отказ 409, журнал отправок.

Боты стенда ходят сюда через `TelegramAPIServer.from_base(...)` (aiogram).
Правила — как у настоящего Bot API в той части, на которую опирается резерв:

- `getUpdates(offset, timeout)`: отдаёт обновления с id ≥ offset; всё, что
  меньше offset, считается подтверждённым и забывается. Пока у бота задан
  вебхук — 409 «Conflict: can't use getUpdates method while webhook is
  active; use deleteWebhook to delete the webhook first».
- `setWebhook(url, certificate, secret_token, …)` / `deleteWebhook` /
  `getWebhookInfo`: один адрес на бот; доставка — POST обновления на url с
  заголовком `X-Telegram-Bot-Api-Secret-Token`; сертификат из `setWebhook`
  — единственный доверенный; ответ не 2xx — повтор с нарастающим интервалом,
  в `getWebhookInfo` — `last_error_message`, `pending_update_count`.
- `sendMessage` и прочие методы отправки — строка в журнал (JSONL, с адресом
  отправителя `from`: у двух процессов одного бота — основы и гостя
   — токен один) и ответ, похожий на настоящий; неизвестные методы —
  `ok: true, result: true`.
- `getFile(file_id)` и скачивание `GET /file/bot<token>/<file_path>` — как у
  настоящего Bot API: бот забирает ими документ, присланный человеком. Файлы —
  у каждого бота свои; документ, отправленный ботом (`sendDocument`), тоже
  остаётся у макета, его `file_id` — в ответе.
- Служебное (не Bot API): `POST /inject/<token>` — положить обновление боту
  (тело — объект обновления без `update_id`); `GET /journal/<token>` — журнал;
  `POST /upload/<token>?name=<имя>` (тело — содержимое файла) — файл, который
  человек пришлёт боту: ответ несёт объект `document`, его кладут в сообщение
  через `/inject`.
- `--poll-max СЕК` (не Bot API): пустой ответ на `getUpdates` — не позже чем
  через столько секунд, какой бы срок ни назвал бот; обновления отдаются сразу,
  как и без него. Бот ставит отметку жизни после первого ответа на опрос, а
  честный длинный опрос держит его десятки секунд — стенду обновления это
  лишнее ожидание. Без параметра срок опроса — тот, что назвал бот.

Запуск: `python -m tests.lab.botapi --listen 127.0.0.1:8081 --journal /tmp/botapi.jsonl [--poll-max 2]`.
"""
from __future__ import annotations

import argparse
import asyncio
import contextvars
import hashlib
import json
import ssl
import tempfile
import time

from aiohttp import ClientSession, TCPConnector, web

_REMOTE: contextvars.ContextVar[str] = contextvars.ContextVar("remote", default="")   # адрес отправителя запроса
NO_FILE = "Bad Request: invalid file_id"
CONFLICT = ("Conflict: can't use getUpdates method while webhook is active; "
            "use deleteWebhook to delete the webhook first")


class Bot:
    def __init__(self, token: str, journal: str, *, poll_max: float | None = None) -> None:
        self.token = token
        self.journal = journal
        self.poll_max = poll_max                 # предел длинного опроса (--poll-max); None — срок бота
        self.updates: list[dict] = []
        self.next_id = 1
        self.msg_id = 1
        self.webhook: dict | None = None
        self.last_error: tuple[int, str] | None = None
        self.wake = asyncio.Event()
        self.deliver_task: asyncio.Task | None = None
        self.files: dict[str, tuple[str, bytes]] = {}   # file_id → (имя, содержимое): присланные и отправленные документы

    @property
    def me(self) -> dict:
        uid = int(self.token.split(":", 1)[0]) if self.token.split(":", 1)[0].isdigit() else 1
        return {"id": uid, "is_bot": True, "first_name": f"bot{uid}", "username": f"lab{uid}_bot"}

    def log(self, method: str, params: dict, remote: str = "") -> None:
        with open(self.journal, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "bot": self.me["id"], "method": method, "params": params,
                                "from": remote}, ensure_ascii=False) + "\n")

    def inject(self, update: dict) -> int:
        uid = self.next_id
        self.next_id += 1
        self.updates.append({"update_id": uid, **update})
        self.wake.set()
        return uid

    def keep_file(self, name: str, data: bytes) -> dict:
        """Положить файл и вернуть объект `document`, каким его несёт сообщение Telegram."""
        fid = f"LAB{len(self.files) + 1:04d}{hashlib.sha256(data).hexdigest()[:24]}"
        self.files[fid] = (name, data)
        return {"file_id": fid, "file_unique_id": fid[:12], "file_name": name,
                "mime_type": "application/octet-stream", "file_size": len(data)}

    def ack_below(self, offset: int) -> None:
        self.updates = [u for u in self.updates if u["update_id"] >= offset]

    def poll_wait(self, timeout: float) -> float:
        """Сколько держать пустой опрос: срок бота, но не дольше poll_max."""
        return timeout if self.poll_max is None else min(timeout, self.poll_max)

    async def poll(self, offset: int, timeout: float, limit: int) -> list[dict]:
        self.ack_below(offset)
        deadline = time.monotonic() + self.poll_wait(timeout)
        while not self.updates and time.monotonic() < deadline:
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=max(0.0, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                break
        return self.updates[:limit]

    # ── вебхук ──────────────────────────────────────────────────────────────
    def set_webhook(self, params: dict, cert_pem: bytes | None) -> None:
        self.webhook = {"url": params.get("url", ""), "secret": params.get("secret_token", ""),
                        "cert": cert_pem, "max_connections": int(params.get("max_connections", 40) or 40),
                        "set_at": time.time()}
        if str(params.get("drop_pending_updates", "")).lower() in ("true", "1"):
            self.updates.clear()
        self.last_error = None
        if self.deliver_task is None or self.deliver_task.done():
            self.deliver_task = asyncio.get_running_loop().create_task(self._deliver_loop())
        self.wake.set()

    def delete_webhook(self, drop_pending: bool) -> None:
        self.webhook = None
        if drop_pending:
            self.updates.clear()
        self.wake.set()

    def webhook_info(self) -> dict:
        info = {"url": self.webhook["url"] if self.webhook else "", "has_custom_certificate": bool(self.webhook and self.webhook["cert"]),
                "pending_update_count": len(self.updates)}
        if self.last_error:
            info["last_error_date"], info["last_error_message"] = self.last_error
        return info

    async def _deliver_loop(self) -> None:
        backoff = 1.0
        while self.webhook:
            if not self.updates:
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass
                continue
            upd = self.updates[0]
            try:
                ok = await self._post(upd)
            except Exception as e:  # noqa: BLE001 — доставка не должна умирать молча
                print(f"доставка {upd['update_id']} бота {self.me['id']}: {e!r}", flush=True)
                ok = False
            if ok:
                self.ack_below(upd["update_id"] + 1)
                backoff = 1.0
            else:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)

    async def _post(self, update: dict) -> bool:
        wh = self.webhook
        if not wh:
            return False
        headers = {"Content-Type": "application/json"}
        if wh["secret"]:
            headers["X-Telegram-Bot-Api-Secret-Token"] = wh["secret"]
        try:
            ctx: ssl.SSLContext | bool = False
            if wh["cert"]:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                with tempfile.NamedTemporaryFile(suffix=".pem", delete=False) as f:
                    f.write(wh["cert"])
                    path = f.name
                ctx.load_verify_locations(path)             # не сертификат — ошибка доставки, как у Telegram
            async with ClientSession(connector=TCPConnector(ssl=ctx)) as s:
                async with s.post(wh["url"], json=update, headers=headers, timeout=10) as r:
                    if 200 <= r.status < 300:
                        return True
                    self.last_error = (int(time.time()), f"Wrong response from the webhook: {r.status}")
        except Exception as e:  # noqa: BLE001
            self.last_error = (int(time.time()), f"Connection failed: {str(e)[:120] or e.__class__.__name__}")
        print(f"доставка {update['update_id']} бота {self.me['id']} на {wh['url']}: {self.last_error[1]}", flush=True)
        return False


class Api:
    def __init__(self, journal: str, *, poll_max: float | None = None) -> None:
        self.journal = journal
        self.poll_max = poll_max
        self.bots: dict[str, Bot] = {}

    def bot(self, token: str) -> Bot:
        if token not in self.bots:
            self.bots[token] = Bot(token, self.journal, poll_max=self.poll_max)
        return self.bots[token]

    async def handle(self, request: web.Request) -> web.Response:
        token, method = request.match_info["token"], request.match_info["method"]
        bot = self.bot(token)
        params: dict = {}
        cert: bytes | None = None
        if request.content_type.startswith("multipart/"):
            # aiogram кладёт файл частью со случайным именем, а в поле — ссылку `attach://<имя>`
            # (как Bot API принимает и его, и файл прямо в поле)
            files: dict[str, bytes] = {}
            names: dict[str, str] = {}
            reader = await request.multipart()
            async for part in reader:
                if part.filename is not None:
                    files[str(part.name)] = bytes(await part.read())
                    names[str(part.name)] = part.filename
                else:
                    params[part.name] = (await part.text())
            ref = str(params.pop("certificate", "") or "")
            cert = files.get(ref[len("attach://"):]) if ref.startswith("attach://") else files.get("certificate")
            if method == "sendDocument":
                # отправленный ботом документ остаётся у макета: его можно скачать и прислать боту обратно
                ref = str(params.get("document", "") or "")
                name = ref[len("attach://"):] if ref.startswith("attach://") else "document"
                if name in files:
                    params["document"] = bot.keep_file(names.get(name) or name, files[name])
        elif request.can_read_body:
            try:
                params = await request.json()
            except ValueError:
                params = dict(await request.post())
        params.update(request.query)
        _REMOTE.set(request.remote or "")                    # у каждого запроса aiohttp — своя задача и контекст
        return await self.call(bot, method, params, cert)

    async def call(self, bot: Bot, method: str, params: dict, cert: bytes | None) -> web.Response:
        def ok(result):
            return web.json_response({"ok": True, "result": result})
        if method == "getMe":
            return ok(bot.me)
        if method == "getUpdates":
            if bot.webhook:
                return web.json_response({"ok": False, "error_code": 409, "description": CONFLICT}, status=409)
            upd = await bot.poll(int(params.get("offset", 0) or 0), float(params.get("timeout", 0) or 0),
                                 int(params.get("limit", 100) or 100))
            return ok(upd)
        if method == "setWebhook":
            bot.set_webhook(params, cert)
            return ok(True)
        if method == "deleteWebhook":
            bot.delete_webhook(str(params.get("drop_pending_updates", "")).lower() in ("true", "1"))
            return ok(True)
        if method == "getWebhookInfo":
            return ok(bot.webhook_info())
        bot.log(method, params, _REMOTE.get())
        if method == "getFile":
            fid = str(params.get("file_id", "") or "")
            if fid not in bot.files:
                return web.json_response({"ok": False, "error_code": 400, "description": NO_FILE}, status=400)
            return ok({"file_id": fid, "file_unique_id": fid[:12], "file_size": len(bot.files[fid][1]),
                       "file_path": f"documents/{fid}"})
        if method in ("sendMessage", "editMessageText", "sendPhoto", "sendDocument", "sendAnimation"):
            bot.msg_id += 1
            chat = params.get("chat_id", 0)
            sent = {"message_id": bot.msg_id, "date": int(time.time()), "chat": {"id": int(chat) if str(chat).lstrip("-").isdigit() else 0, "type": "private"},
                    "text": params.get("text", "")}
            if isinstance(params.get("document"), dict):
                sent["document"] = params["document"]
            return ok(sent)
        return ok(True)

    async def upload(self, request: web.Request) -> web.Response:
        """Файл, который человек пришлёт боту: тело запроса — содержимое, `name` — имя. Ответ —
        объект `document` для сообщения, которое затем кладётся через `/inject`."""
        bot = self.bot(request.match_info["token"])
        return web.json_response({"ok": True, "document": bot.keep_file(request.query.get("name", "file.bin"),
                                                                        await request.read())})

    async def download(self, request: web.Request) -> web.Response:
        """Скачивание по `file_path` из ответа `getFile` — как `https://api.telegram.org/file/bot<токен>/<путь>`."""
        bot = self.bot(request.match_info["token"])
        fid = request.match_info["path"].rpartition("/")[2]
        if fid not in bot.files:
            return web.json_response({"ok": False, "error_code": 404, "description": "Not Found"}, status=404)
        return web.Response(body=bot.files[fid][1], content_type="application/octet-stream")

    async def inject(self, request: web.Request) -> web.Response:
        bot = self.bot(request.match_info["token"])
        uid = bot.inject(await request.json())
        return web.json_response({"ok": True, "update_id": uid})

    async def journal_get(self, request: web.Request) -> web.Response:
        bot = self.bot(request.match_info["token"])
        try:
            with open(self.journal, encoding="utf-8") as f:
                rows = [json.loads(l) for l in f if l.strip()]
        except OSError:
            rows = []
        return web.json_response([r for r in rows if r.get("bot") == bot.me["id"]])


API_KEY = web.AppKey("api", Api)


def make_app(journal: str, *, poll_max: float | None = None) -> web.Application:
    api = Api(journal, poll_max=poll_max)
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app[API_KEY] = api                                        # состояние ботов — для тестов макета
    app.router.add_route("*", "/bot{token}/{method}", api.handle)
    app.router.add_get("/file/bot{token}/{path:.+}", api.download)
    app.router.add_post("/upload/{token}", api.upload)
    app.router.add_post("/inject/{token}", api.inject)
    app.router.add_get("/journal/{token}", api.journal_get)
    return app


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--listen", default="127.0.0.1:8081")
    p.add_argument("--journal", default="/tmp/botapi.jsonl")
    p.add_argument("--poll-max", type=float, default=None, metavar="СЕК",
                   help="пустой ответ на getUpdates не позже чем через столько секунд (по умолчанию — срок бота)")
    a = p.parse_args()
    if a.poll_max is not None and a.poll_max < 0:
        p.error("--poll-max: не меньше нуля")
    host, _, port = a.listen.rpartition(":")
    web.run_app(make_app(a.journal, poll_max=a.poll_max), host=host or "127.0.0.1", port=int(port))


if __name__ == "__main__":
    main()
