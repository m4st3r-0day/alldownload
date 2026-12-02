"""MEGA: file e cartelle finti cifrati come fa MEGA; decifratura, anche ripresa a metà; quota 509."""
import asyncio
import json
import os

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from picfinder import plugins
from picfinder.core import Downloader
from picfinder.plugins import mega


def _enc_attrs(key: bytes, attrs: dict) -> str:
    raw = b"MEGA" + json.dumps(attrs).encode()
    raw += b"\0" * (-len(raw) % 16)
    e = Cipher(algorithms.AES(key), modes.CBC(b"\0" * 16)).encryptor()
    return mega.b64e(e.update(raw) + e.finalize())


def _ctr(key: bytes, nonce: bytes, data: bytes) -> bytes:
    e = Cipher(algorithms.AES(key), modes.CTR(nonce + b"\0" * 8)).encryptor()
    return e.update(data) + e.finalize()


def _file_secret():
    raw = os.urandom(32)
    key, nonce = mega.file_key(raw)
    return raw, key, nonce


def test_link_riconosciuti():
    assert plugins.find_plugin("https://mega.nz/file/AbCdEfGh#" + "k" * 43).NAME == "MEGA"
    assert plugins.find_plugin("https://mega.nz/folder/AbCdEfGh#" + "k" * 22).NAME == "MEGA"
    assert plugins.find_plugin("https://mega.nz/#F!AbCdEfGh!" + "k" * 22).NAME == "MEGA"
    assert not mega.match("https://mega.nz/file/AbCdEfGh")            # senza chiave non si può


def test_decifratura_ripresa_a_meta():
    raw, key, nonce = _file_secret()
    plain = os.urandom(1000)
    enc = _ctr(key, nonce, plain)
    for cut in (0, 1, 16, 17, 333, 999):
        d = mega.CtrDecryptor(key, nonce, cut)
        assert d.update(enc[cut:]) == plain[cut:]


def test_file_singolo_scaricato_e_decifrato(tmp_path):
    raw, key, nonce = _file_secret()
    plain = b"\xff\xd8\xff\xe0" + os.urandom(5000) + b"\xff\xd9"
    enc = _ctr(key, nonce, plain)
    link = f"https://mega.nz/file/H4ndle01#{mega.b64e(raw)}"

    def h(req):
        u = str(req.url)
        if u.startswith(mega.API):
            body = json.loads(req.content)[0]
            assert body == {"a": "g", "g": 1, "ssl": 2, "p": "H4ndle01"}
            return httpx.Response(200, json=[{"s": len(plain), "at": _enc_attrs(key, {"n": "Foto mare.jpg"}),
                                              "g": "https://gfs1.userstorage.mega.co.nz/dl/xyz"}])
        if u == "https://gfs1.userstorage.mega.co.nz/dl/xyz":
            return httpx.Response(200, content=enc, headers={"content-type": "application/octet-stream"})
        return httpx.Response(404)

    dl = Downloader(tmp_path / "out", transport=httpx.MockTransport(h))
    stats = asyncio.run(dl.run(link))
    assert stats["done"] == 1
    assert (tmp_path / "out" / "Foto mare.jpg").read_bytes() == plain


def test_cartella_con_sottocartelle(tmp_path):
    master = os.urandom(16)

    def ecb(data):
        e = Cipher(algorithms.AES(master), modes.ECB()).encryptor()
        return mega.b64e(e.update(data) + e.finalize())

    rk, sk = os.urandom(16), os.urandom(16)
    f1, k1, n1 = _file_secret()
    f2, k2, n2 = _file_secret()
    nodes = [
        {"h": "ROOT0001", "p": "XXXXXXXX", "t": 1, "a": _enc_attrs(rk, {"n": "Vacanze"}), "k": "ROOT0001:" + ecb(rk)},
        {"h": "SUB00001", "p": "ROOT0001", "t": 1, "a": _enc_attrs(sk, {"n": "Giorno 2"}), "k": "ROOT0001:" + ecb(sk)},
        {"h": "FILE0001", "p": "ROOT0001", "t": 0, "s": 4, "a": _enc_attrs(k1, {"n": "a.txt"}), "k": "ROOT0001:" + ecb(f1)},
        {"h": "FILE0002", "p": "SUB00001", "t": 0, "s": 4, "a": _enc_attrs(k2, {"n": "b.txt"}), "k": "ROOT0001:" + ecb(f2)},
    ]
    data = {"FILE0001": _ctr(k1, n1, b"AAAA"), "FILE0002": _ctr(k2, n2, b"BBBB")}

    def h(req):
        u = str(req.url)
        if u.startswith(mega.API):
            assert "&n=F0lder01" in u
            body = json.loads(req.content)[0]
            if body["a"] == "f":
                return httpx.Response(200, json=[{"f": nodes}])
            return httpx.Response(200, json=[{"s": 4, "g": f"https://gfs2.userstorage.mega.co.nz/{body['n']}"}])
        name = u.rsplit("/", 1)[-1]
        return httpx.Response(200, content=data[name]) if name in data else httpx.Response(404)

    dl = Downloader(tmp_path / "out", transport=httpx.MockTransport(h), patterns=None)
    stats = asyncio.run(dl.run(f"https://mega.nz/folder/F0lder01#{mega.b64e(master)}"))
    assert stats["done"] == 2
    assert (tmp_path / "out" / "Vacanze" / "a.txt").read_bytes() == b"AAAA"
    assert (tmp_path / "out" / "Vacanze" / "Giorno 2" / "b.txt").read_bytes() == b"BBBB"


def test_quota_finita_si_ferma_senza_cambiare_proxy(tmp_path):
    raw, key, nonce = _file_secret()
    calls = []

    def h(req):
        u = str(req.url)
        if u.startswith(mega.API):
            n = json.loads(req.content)[0]["p"]
            return httpx.Response(200, json=[{"s": 10, "at": _enc_attrs(key, {"n": f"{n}.jpg"}),
                                              "g": f"https://gfs9.userstorage.mega.co.nz/{n}"}])
        calls.append(u)
        return httpx.Response(509, text="Bandwidth Limit Exceeded")

    events = []
    dl = Downloader(tmp_path / "out", transport=httpx.MockTransport(h), on_event=lambda k, d: events.append((k, d)))
    found = asyncio.run(dl.scan(f"https://mega.nz/file/Aaaaaaa1#{mega.b64e(raw)}"))
    found += asyncio.run(dl.scan(f"https://mega.nz/file/Bbbbbbb2#{mega.b64e(raw)}"))
    stats = asyncio.run(dl.download(found))
    assert stats["failed"] == 2
    assert len(calls) == 1                           # dopo il primo 509 non chiede più a MEGA
    warns = [d["message"] for k, d in events if k == "warning"]
    assert len(warns) == 1 and "quota" in warns[0]
