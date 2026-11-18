"""Эталонные векторы провода, снятые с выпуска 4.2.0, и входы-заглушки, на которых они сняты.

Каждый вектор получен кодом тега `v4.2.0` (`git archive v4.2.0 awgbot` во временный каталог, отдельный
интерпретатор `python -I`, ничего из нынешнего дерева не импортируется) на входах ниже; рядом с константой
названа функция 4.2.0, которая его дала. Тест сверяет с ними новое тело провода: договор называет эти
части неизменными с 4.2.0 (строки доменов и персонализации, конверт GL1, подпись токена `GW1`, код
подтверждения и ключ ящика сопряжения, двоичная запись токена `AWGJ1`, отпечаток фидов). Разошёлся вектор —
сломан провод, который читают установщик на bash и переходный пакет, а не только тест.
"""
from __future__ import annotations

import base64

# ── входы (заглушки) ─────────────────────────────────────────────────────────
LINK_PRIV = base64.b64encode(b"DUMMY-WIRE-LINK-PRIVATE-KEY-32B!").decode()
LINK_PSK = base64.b64encode(b"DUMMY-WIRE-LINK-PRESHARED-32B!!!").decode()
NOW = 1_700_000_000
GW_NONCE = bytes(range(16))                       # нонс шлюза (первым словом)
SRV_NONCE = bytes(range(16, 32))                  # нонс сервера — им подписаны слова шлюза после первого
UPLINK_PUB = "DUMMYuplinkPUBKEYdummyDUMMYdummyDUMMYdummy0="

JOIN_ID = "0123456789abcdef"
SAS_GW_EPH = b"\x01" * 32
SAS_SRV_EPH = b"\x02" * 32
SAS_K = b"\x03" * 32
X_PRIV_A = b"\x11" * 32
X_PRIV_B = b"\x22" * 32

# ── ключи каналов ────────────────────────────────────────────────────────────
# util/bundlecrypt.derive_key(LINK_PRIV)
DERIVE_KEY = "6ca156e2202a15f23510964c2017d9d85f5daa26fefa89209b6492d2d6e455f2"
# util/gwlink.channel_key(LINK_PRIV)
CHANNEL_KEY = "71abeb765354b28ef614b37786d2c11a1207a0a3df3fa8ad313075aede4efa9a"
# util/pairproto.pair_key(LINK_PRIV)
PAIR_KEY = "6b19a1e88bc460506b7abc5f2ddba1b7c5298c984b581f1856f2de00208127dd"
# util/pairproto.guest_key(LINK_PSK)
GUEST_KEY = "f0436395345a039a569d2779e7bf55ae58ce7d111339fe8ae666032a5cf64022"
# util/wgkeys.pubkey_of(LINK_PRIV)
PUBKEY_OF_LINK_PRIV = base64.b64encode(bytes.fromhex("5db80dbed7ade9153f2faf24753b5f25dad8eb5be453e3e28e9a02d32e9d2d21")).decode()

# ── конверт GL1 ──────────────────────────────────────────────────────────────
# util/gwlink.nonce_b64(GW_NONCE)
NONCE_B64 = "AAECAwQFBgcICQoLDA0ODw"
# util/gwlink.pack(channel_key, "hello", {"proto": 2, "agent": "5.0.0", "line": "5.0.0", "nonce": NONCE_B64},
#                  seq=0, now=NOW) — первое слово, без нонса
PACK_HELLO = ("GL1:eyJwcm90byI6MiwiYWdlbnQiOiI1LjAuMCIsImxpbmUiOiI1LjAuMCIsIm5vbmNlIjoiQUFFQ0F3UUZCZ2NJQ1FvTERBME9Ed"
              "yIsInQiOiJoZWxsbyIsInNlcSI6MCwidHMiOjE3MDAwMDAwMDB9.X1a-fXnQ2CEiIpJgJUJEk_4NFPo\n")
HELLO_BODY = {"proto": 2, "agent": "5.0.0", "line": "5.0.0", "nonce": NONCE_B64}
# util/gwlink.pack(channel_key, "snap", {"name": "шлюз", "rev": 7}, seq=3, pad=512, now=NOW, nonce=SRV_NONCE)
PACK_PAD = (
    "GL1:eyJuYW1lIjoi0YjQu9GO0LciLCJyZXYiOjcsInQiOiJzbmFwIiwic2VxIjozLCJ0cyI6MTcwMDAwMDAwMCwiXyI6IiAgICAg"
    "ICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAg"
    "ICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAg"
    "ICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAg"
    "ICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIn0.Bpg4KoXZe2KZuTY8"
    "CuqJWPkDd5Y\n")
PAD_BODY = {"name": "шлюз", "rev": 7}
# util/gwlink.pack(channel_key, "delta", {"rev": 8, "x": None, "l": [1, "a"]}, seq=4, pad=256, now=NOW + 1.5,
#                  nonce=SRV_NONCE) — время конверта целым
PACK_DELTA = (
    "GL1:eyJyZXYiOjgsIngiOm51bGwsImwiOlsxLCJhIl0sInQiOiJkZWx0YSIsInNlcSI6NCwidHMiOjE3MDAwMDAwMDEsIl8iOiIg"
    "ICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAg"
    "ICAgICAgICAgICAgICAgICAgIn0.x2RQLRE8YpHM19lRyb3eYq5kPqA\n")
DELTA_BODY = {"rev": 8, "x": None, "l": [1, "a"]}

# ── код подтверждения и ключ ящика сопряжения ────────────────────────────────
# util/joinsas.code(JOIN_ID, 3, SAS_GW_EPH, SAS_SRV_EPH, SAS_K)
SAS_JOIN = "NQX0TY"
# util/joinsas.code(JOIN_ID, None, SAS_GW_EPH, SAS_SRV_EPH, SAS_K)
SAS_JOIN_NO_SLOT = "D7H9HF"
# util/joinsas.code(JOIN_ID, None, SAS_GW_EPH, SAS_SRV_EPH, SAS_K, PAIR_SAS_TAG)
SAS_PAIR = "5RGB7Y"
# util/joinsas.pair_key(JOIN_ID, SAS_K)
KP_JOIN = "2c901563e1b33960979773abeb991f2ca5378c2db474934288f05c3552037001"
# util/joinsas.pair_key(JOIN_ID, SAS_K, PAIR_KEY_TAG)
KP_PAIR = "5352aa1cc9ac9c748af62c93ff903884992a9ba211ce4a79b1aa56bba4f6d81a"
# X25519: открытые ключи X_PRIV_A, X_PRIV_B и util/joinsas.shared(X_PRIV_A, pub_b) = shared(X_PRIV_B, pub_a)
X_PUB_A = "7b4e909bbe7ffe44c465a220037d608ee35897d31ef972f07f74892cb0f73f13"
X_PUB_B = "0faa684ed28867b97f4a6a2dee5df8ce974e76b7018e3f22a1c4cf2678570f20"
X_SHARED = "9e004098efc091d4ec2663b4e9f5cfd4d7064571690b4bea97ab146ab9f35056"
# util/joinsas.seal(bytes.fromhex(KP_JOIN), SEALED_DATA) — ящик со случайным нонсом: сверяется открытием
SEALED_DATA = {"slot": 3, "name": "gw-one", "admin": []}
SEALED = ("29277d016eec763e994a931437f7c3d13be87de513a6895e57193a1904b76875b327e54ab79778c4d924eaf7fc423bd7f844b92d5a9f"
          "2d558d0de3e34c0ca1dca202894bba35042a4b8a13d046")

# ── токен команды подключения AWGJ1 ──────────────────────────────────────────
# util/jointoken.encode(JoinToken(slot=3, version="5.0.0.1", join_id=JOIN_ID, expires=NOW + 3600,
#     host="vpn.example.org", link_port=51820, channel_port=8787, gw_addr="10.99.0.2", vps_pub=b"\x0a" * 32,
#     gw_priv=b"\x0b" * 32, jc=4, jmin=40, jmax=70, s=(10, 20, 30, 40),
#     h=((100, 200), (300, 400), (500, 600), (700, 800))))
JOIN_TOKEN = ("AWGJ1.AQMFAAABASNFZ4mrze9lU_8QD3Zwbi5leGFtcGxlLm9yZ8psIlMKYwACCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCg"
              "oLCwsLCwsLCwsLCwsLCwsLCwsLCwsLCwsLCwsLCwsLCwQoRgoUHigAAABkAAAAyAAAASwAAAGQAAAB9AAAAlgAAAK8AAADIL3Xgjw")
# util/tokenwire.version_bytes("5.0.0.1", …)
VERSION_BYTES_5001 = "05000001"

# ── токен пометки GW1 ────────────────────────────────────────────────────────
# util/gwsign.sign(LINK_PRIV, "claim", UPLINK_PUB, "gw-host") при time.time() = NOW и os.urandom(8) = b"\xab" * 8
GW1 = ("GW1:eyJhY3QiOiJjbGFpbSIsInB1YiI6IkRVTU1ZdXBsaW5rUFVCS0VZZHVtbXlEVU1NWWR1bW15RFVNTVlkdW1teTA9IiwidHMiOjE3MDAwM"
       "DAwMDAsIm5vbmNlIjoiYWJhYmFiYWJhYmFiYWJhYiIsImhvc3QiOiJndy1ob3N0In0.l7I3Xt2l9v0ae7tqofFSwEGZaxo")
# то же с полем `caps` (возможности 4.2.0) — лишнее поле, подпись его покрывает
GW1_CAPS = ("GW1:eyJhY3QiOiJjbGFpbSIsInB1YiI6IkRVTU1ZdXBsaW5rUFVCS0VZZHVtbXlEVU1NWWR1bW15RFVNTVlkdW1teTA9IiwidHMiOjE3M"
            "DAwMDAwMDAsIm5vbmNlIjoiYWJhYmFiYWJhYmFiYWJhYiIsImhvc3QiOiJndy1ob3N0IiwiY2FwcyI6WyJpZDEiXX0.f4Z3T8OnO68W6Q1-"
            "soJAhN3scv4")
GW1_NONCE = "ab" * 8

# ── отпечаток фидов ──────────────────────────────────────────────────────────
# util/gwlink.feeds_hash("a.example.org\n", "198.51.100.0/24\n")
FEEDS_HASH = "c391e146537a617791608a6b61bf49dddea1747a9a9fa27ec98e81510ca85625"

# ── первое слово шлюза 4.2.0 (чужая форма) ───────────────────────────────────
# тело по v4.2.0:awgbot/runtime/linkclient/session.py:90-114: proto, agent, nonce, lists_hash, svc_hash,
# own_hash, caps — без `line`
HELLO_42 = {"t": "hello", "seq": 0, "ts": NOW, "proto": 2, "agent": "4.2.0", "nonce": NONCE_B64,
            "lists_hash": "", "svc_hash": "", "own_hash": "", "caps": ["id1", "keep1", "upd1", "quo1", "addr1"]}
