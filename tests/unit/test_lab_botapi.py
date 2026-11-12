"""Макет Bot API стенда (tests/lab/botapi.py): на нём сценарии резерва
проверяют, какой процесс отвечает в Telegram. Макет обязан вести себя как
настоящий Bot API в той части, на которую опирается резерв: опрос с
подтверждением через offset, отказ 409 при заданном вебхуке, вебхук с
заголовком секрета и повтором при отказе приёмника, журнал отправок.

Цена ошибки: макет, который отдаёт обновления при вебхуке, — сценарий
«основа не должна отвечать после переезда» зелёный, хотя на настоящем
Telegram она бы получила 409 (или наоборот); доставка без заголовка
секрета — приёмник гостя, проверяющий секрет, на стенде
отвергает всё, и сценарии переезда падают не по делу; журнал, в котором
смешаны боты, — сценарий видит ответ не того бота.

Сервер — `aiohttp.test_utils.TestServer` на петле, приёмник вебхука — свой
aiohttp-приёмник там же, HTTP без TLS (сертификат не задан).
"""
from __future__ import annotations

import asyncio

import pytest
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tests.lab import botapi

pytestmark = pytest.mark.unit

_REAL_REQUEST = AiohttpSession.make_request     # до подмены «сеть в тестах закрыта»: макет — на петле
TOKEN = "123456789:AA-DUMMY"
OTHER = "987654321:BB-DUMMY"


@pytest.fixture()
async def api(tmp_path):
    client = TestClient(TestServer(botapi.make_app(str(tmp_path / "journal.jsonl"))))
    await client.start_server()
    yield client
    await client.close()


async def _call(api, method, token=TOKEN, **params):
    r = await api.post(f"/bot{token}/{method}", json=params)
    return r.status, await r.json()


async def _inject(api, n, token=TOKEN):
    ids = []
    for i in range(n):
        r = await api.post(f"/inject/{token}", json={"message": {"message_id": i, "text": f"/start {i}"}})
        ids.append((await r.json())["update_id"])
    return ids


@pytest.fixture()
async def receiver():
    """Приёмник вебхука: копит (заголовок секрета, тело); `status` — что
    отвечать."""
    state = {"got": [], "status": 200}

    async def hook(request):
        state["got"].append((request.headers.get("X-Telegram-Bot-Api-Secret-Token"), await request.json()))
        return web.Response(status=state["status"])

    app = web.Application()
    app.router.add_post("/hook", hook)
    srv = TestServer(app)
    await srv.start_server()
    state["url"] = str(srv.make_url("/hook"))
    yield state
    await srv.close()


async def _until(cond, timeout=8.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if cond():
            return True
        await asyncio.sleep(0.05)
    return cond()


# ── опрос ────────────────────────────────────────────────────────────────────

async def test_get_updates_with_an_offset_confirms_what_came_before(api):
    ids = await _inject(api, 3)
    status, body = await _call(api, "getUpdates", offset=0, timeout=0)
    assert status == 200 and [u["update_id"] for u in body["result"]] == ids
    _, body = await _call(api, "getUpdates", offset=ids[1] + 1, timeout=0)
    assert [u["update_id"] for u in body["result"]] == ids[2:], "offset не подтвердил прежние"
    _, body = await _call(api, "getUpdates", offset=0, timeout=0)
    assert [u["update_id"] for u in body["result"]] == ids[2:], "подтверждённые вернулись"


async def test_long_polling_wakes_up_on_a_new_update(api):
    poll = asyncio.create_task(_call(api, "getUpdates", offset=0, timeout=5))
    await asyncio.sleep(0.2)
    ids = await _inject(api, 1)
    _, body = await asyncio.wait_for(poll, 3)
    assert [u["update_id"] for u in body["result"]] == ids


# ── вебхук ───────────────────────────────────────────────────────────────────

async def test_get_updates_is_refused_with_409_while_a_webhook_is_set(api, receiver):
    _, body = await _call(api, "setWebhook", url=receiver["url"], secret_token="DUMMY-secret")
    assert body == {"ok": True, "result": True}
    status, body = await _call(api, "getUpdates", offset=0, timeout=0)
    assert status == 409 and body["error_code"] == 409
    assert "can't use getUpdates method while webhook is active" in body["description"]
    await _call(api, "deleteWebhook")
    status, body = await _call(api, "getUpdates", offset=0, timeout=0)
    assert status == 200 and body["ok"], "после deleteWebhook опрос снова разрешён"


async def test_the_webhook_gets_the_update_with_the_secret_header(api, receiver):
    await _call(api, "setWebhook", url=receiver["url"], secret_token="DUMMY-secret")
    ids = await _inject(api, 2)
    assert await _until(lambda: len(receiver["got"]) == 2), "вебхук не получил обновления"
    assert [(s, u["update_id"]) for s, u in receiver["got"]] == [("DUMMY-secret", ids[0]), ("DUMMY-secret", ids[1])]
    _, body = await _call(api, "getWebhookInfo")
    info = body["result"]
    assert info["url"] == receiver["url"] and info["pending_update_count"] == 0
    assert info["has_custom_certificate"] is False and "last_error_message" not in info
    await _call(api, "deleteWebhook")


async def test_a_refusing_receiver_keeps_the_update_pending_and_shows_the_error(api, receiver):
    receiver["status"] = 500
    await _call(api, "setWebhook", url=receiver["url"], secret_token="DUMMY-secret")
    await _inject(api, 1)
    assert await _until(lambda: len(receiver["got"]) >= 1)

    async def info():
        return (await _call(api, "getWebhookInfo"))[1]["result"]
    got = await info()
    for _ in range(40):
        if "last_error_message" in got:
            break
        await asyncio.sleep(0.05)
        got = await info()
    assert got["pending_update_count"] == 1, "отвергнутое обновление потеряно"
    assert "500" in got.get("last_error_message", ""), got
    receiver["status"] = 200
    assert await _until(lambda: len(receiver["got"]) >= 2, timeout=6), "после отказа нет повтора"
    await _call(api, "deleteWebhook")


async def test_a_certificate_sent_as_attach_reference_is_the_trusted_one(api, receiver):
    """aiogram шлёт сертификат setWebhook частью со случайным именем и ссылкой `attach://` в поле:
    макет должен взять файл, а не строку ссылки (иначе ни одна доставка вебхука с сертификатом не
    проходит — сценарии с гостем не видят ни ответов, ни ошибок доставки)."""
    from aiohttp import FormData
    form = FormData()
    form.add_field("url", receiver["url"])
    form.add_field("certificate", "attach://f1")
    form.add_field("f1", b"-----BEGIN CERTIFICATE-----\nDUMMY\n-----END CERTIFICATE-----\n", filename="cert.pem")
    r = await api.post(f"/bot{TOKEN}/setWebhook", data=form)
    assert (await r.json())["ok"]
    bot = api.server.app[botapi.API_KEY].bot(TOKEN)
    assert bot.webhook["cert"].startswith(b"-----BEGIN CERTIFICATE-----"), bot.webhook["cert"][:40]
    _, body = await _call(api, "getWebhookInfo")
    assert body["result"]["has_custom_certificate"] is True


async def test_a_broken_certificate_is_a_delivery_error_not_a_dead_delivery(api, receiver):
    """Сертификат, который не читается, — ошибка доставки в getWebhookInfo и повтор, а не молча
    умершая задача доставки (сценарий ждал бы ошибку, которой макет никогда не покажет)."""
    from aiohttp import FormData
    form = FormData()
    form.add_field("url", receiver["url"].replace("http://", "https://"))
    form.add_field("certificate", "attach://f1")
    form.add_field("f1", b"not a certificate", filename="cert.pem")
    await api.post(f"/bot{TOKEN}/setWebhook", data=form)
    await _inject(api, 1)

    async def info():
        return (await _call(api, "getWebhookInfo"))[1]["result"]
    for _ in range(80):
        got = await info()
        if "last_error_message" in got:
            break
        await asyncio.sleep(0.05)
    assert "last_error_date" in got and got["pending_update_count"] == 1, got
    assert not api.server.app[botapi.API_KEY].bot(TOKEN).deliver_task.done(), "задача доставки умерла"
    await _call(api, "deleteWebhook")


async def test_drop_pending_updates_clears_the_queue(api, receiver):
    await _inject(api, 2)
    await _call(api, "deleteWebhook", drop_pending_updates=True)
    _, body = await _call(api, "getUpdates", offset=0, timeout=0)
    assert body["result"] == []
    await _inject(api, 1)
    receiver["status"] = 500                                     # чтобы доставка не съела очередь сама
    await _call(api, "setWebhook", url=receiver["url"], drop_pending_updates=True)
    _, body = await _call(api, "getWebhookInfo")
    assert body["result"]["pending_update_count"] == 0
    await _call(api, "deleteWebhook")


# ── отправка и журнал ────────────────────────────────────────────────────────

async def test_send_message_answers_like_telegram_and_lands_in_the_journal(api):
    _, a = await _call(api, "sendMessage", chat_id=555001, text="первое")
    _, b = await _call(api, "sendMessage", chat_id=555001, text="второе")
    assert a["ok"] and b["result"]["message_id"] > a["result"]["message_id"]
    assert a["result"]["chat"]["id"] == 555001 and a["result"]["text"] == "первое"
    await _call(api, "sendMessage", token=OTHER, chat_id=1, text="чужой бот")
    r = await api.get(f"/journal/{TOKEN}")
    rows = await r.json()
    assert [(x["method"], x["params"]["text"]) for x in rows] == [("sendMessage", "первое"), ("sendMessage", "второе")], \
        "журнал бота смешан с чужим"


async def test_get_me_and_unknown_methods_answer_ok(api):
    _, me = await _call(api, "getMe")
    assert me["result"]["id"] == 123456789 and me["result"]["is_bot"] is True
    _, body = await _call(api, "setMyCommands", commands=[])
    assert body == {"ok": True, "result": True}


# ── предел длинного опроса (--poll-max) ──────────────────────────────────────
# Стенд обновления ждёт отметку жизни бота после первого ответа на опрос: макет
# с пределом отвечает пустым ответом раньше срока бота, обновления — сразу.

@pytest.fixture()
async def quick_api(tmp_path):
    """Макет с пределом опроса: бот просит 50 с, макет держит не дольше 0,2 с."""
    client = TestClient(TestServer(botapi.make_app(str(tmp_path / "journal.jsonl"), poll_max=0.2)))
    await client.start_server()
    yield client
    await client.close()


def test_without_the_limit_the_poll_is_held_as_long_as_the_bot_asked(tmp_path):
    """Без предела срок пустого опроса — тот, что назвал бот (стенды пары)."""
    bot = botapi.Api(str(tmp_path / "j.jsonl")).bot(TOKEN)
    assert bot.poll_wait(50) == 50 and bot.poll_wait(0) == 0


def test_the_limit_shortens_only_a_longer_poll(tmp_path):
    bot = botapi.Api(str(tmp_path / "j.jsonl"), poll_max=2).bot(TOKEN)
    assert bot.poll_wait(50) == 2 and bot.poll_wait(1) == 1 and bot.poll_wait(0) == 0


async def test_with_the_limit_an_empty_poll_answers_early(quick_api):
    status, body = await asyncio.wait_for(_call(quick_api, "getUpdates", offset=0, timeout=50), 10)
    assert status == 200 and body == {"ok": True, "result": []}


async def test_with_the_limit_an_update_still_comes_at_once(tmp_path):
    client = TestClient(TestServer(botapi.make_app(str(tmp_path / "journal.jsonl"), poll_max=30)))
    await client.start_server()
    try:
        poll = asyncio.create_task(_call(client, "getUpdates", offset=0, timeout=50))
        bot = client.server.app[botapi.API_KEY].bot(TOKEN)
        # опрос дошёл до ожидания: очередь пуста, событие сброшено, ответа нет
        assert await _until(lambda: not bot.wake.is_set() and not poll.done())
        ids = await _inject(client, 1)
        _, body = await asyncio.wait_for(poll, 5)
        assert [u["update_id"] for u in body["result"]] == ids
    finally:
        await client.close()


def test_the_command_line_takes_the_limit(monkeypatch, tmp_path):
    got: dict = {}
    monkeypatch.setattr(botapi.web, "run_app", lambda app, **kw: got.update(app=app, **kw))
    monkeypatch.setattr("sys.argv", ["botapi", "--listen", "127.0.0.1:18081", "--journal", str(tmp_path / "j"),
                                     "--poll-max", "2"])
    botapi.main()
    assert got["app"][botapi.API_KEY].poll_max == 2.0 and got["port"] == 18081
    monkeypatch.setattr("sys.argv", ["botapi", "--journal", str(tmp_path / "j")])
    botapi.main()
    assert got["app"][botapi.API_KEY].poll_max is None, "без параметра предела нет"


# ── файлы: человек присылает документ, бот его забирает ───────────────────────

BLOB = bytes(range(256)) * 40


async def _upload(api, name="DUMMY.bin", data=BLOB, token=TOKEN):
    r = await api.post(f"/upload/{token}", params={"name": name}, data=data)
    return (await r.json())["document"]


async def test_an_uploaded_file_comes_to_the_bot_as_a_document_and_is_fetched_back(api):
    doc = await _upload(api)
    assert doc["file_name"] == "DUMMY.bin" and doc["file_size"] == len(BLOB)
    await api.post(f"/inject/{TOKEN}", json={"message": {"message_id": 7, "document": doc}})
    _, upd = await _call(api, "getUpdates", offset=0, timeout=0)
    assert upd["result"][0]["message"]["document"]["file_id"] == doc["file_id"]
    status, got = await _call(api, "getFile", file_id=doc["file_id"])
    assert status == 200 and got["result"]["file_size"] == len(BLOB)
    r = await api.get(f"/file/bot{TOKEN}/{got['result']['file_path']}")
    assert r.status == 200 and await r.read() == BLOB


async def test_an_unknown_file_is_refused_and_files_of_bots_do_not_mix(api):
    doc = await _upload(api)
    status, got = await _call(api, "getFile", file_id="DUMMY-none")
    assert status == 400 and got["ok"] is False
    status, got = await _call(api, "getFile", token=OTHER, file_id=doc["file_id"])
    assert status == 400, "бот получил файл, присланный другому боту"
    r = await api.get(f"/file/bot{OTHER}/documents/{doc['file_id']}")
    assert r.status == 404


async def test_two_uploads_of_the_same_bytes_are_two_files(api):
    one, two = await _upload(api, "a.bin"), await _upload(api, "b.bin")
    assert one["file_id"] != two["file_id"] and (one["file_name"], two["file_name"]) == ("a.bin", "b.bin")


async def test_the_bot_client_downloads_the_document_the_way_the_handlers_do(api):
    """Обработчики бота зовут `bot.download(document)` — тем же клиентом, тем же порядком
    (`getFile`, затем скачивание по `file_path`), через адрес макета вместо Telegram."""
    import io

    from aiogram import Bot
    from aiogram.client.telegram import TelegramAPIServer
    from aiogram.types import Document

    class _Open(AiohttpSession):
        make_request = _REAL_REQUEST

    doc = await _upload(api, "DUMMY.tgz")
    base = str(api.server.make_url("")).rstrip("/")
    bot = Bot(TOKEN, session=_Open(api=TelegramAPIServer.from_base(base)))
    try:
        buf = io.BytesIO()
        await bot.download(Document(**doc), destination=buf)
        assert buf.getvalue() == BLOB
    finally:
        await bot.session.close()


async def test_a_document_sent_by_the_bot_stays_with_the_mock_and_can_be_sent_back(api):
    from aiohttp import FormData

    form = FormData()
    form.add_field("chat_id", "5")
    form.add_field("document", "attach://part1")
    form.add_field("part1", BLOB, filename="DUMMY-backup.tgz", content_type="application/octet-stream")
    r = await api.post(f"/bot{TOKEN}/sendDocument", data=form)
    sent = (await r.json())["result"]
    assert sent["document"]["file_name"] == "DUMMY-backup.tgz" and sent["document"]["file_size"] == len(BLOB)
    _, got = await _call(api, "getFile", file_id=sent["document"]["file_id"])
    r = await api.get(f"/file/bot{TOKEN}/{got['result']['file_path']}")
    assert await r.read() == BLOB
    j = await (await api.get(f"/journal/{TOKEN}")).json()
    row = [x for x in j if x["method"] == "sendDocument"][-1]
    assert row["params"]["document"]["file_id"] == sent["document"]["file_id"], "в журнале не видно, какой файл ушёл"

