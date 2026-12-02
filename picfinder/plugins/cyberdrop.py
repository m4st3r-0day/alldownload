"""Cyberdrop: album «/a/<id>» e file «/f/<id>».

Codice nostro, dalle regole del template EPF n. 820:
  album  la pagina ha i link «/f/<id>»; per ognuno «https://api.<dominio>/api/file/auth/<id>» dà
         {"url": indirizzo del file, "name": nome}
Cartella: titolo dell'album. Il sito a volte chiede «non sei un robot»: browser interno.
"""
from __future__ import annotations

import re
import sys

from ..core import PluginError, RemoteFile
from ..logs import log
from ._gallery import title_without
from ._kit import Page, clean_name, kit_for, name_from_url

NAME = "Cyberdrop"
PREFERRED = True
ACCEPTS_SESSION = True
NEEDS_BROWSER = True
BROWSER_MESSAGE = "Se il sito chiede di dimostrare che non sei un robot, fallo; poi premi «Continua download»."
BROWSER_USEFUL = r"api\.cyberdrop\.[^/]+/api/"
TESTED = ""
DELAY = (3.0, 6.0)

_RE = re.compile(r"^https?://(?:www\.)?(cyberdrop\.[a-z]+)/([af])/([^/?#]+)", re.I)
_FILE = re.compile(r'href="/f/([^"/?#]+)"')


def match(url: str) -> bool:
    return bool(_RE.match(url))


async def _file(kit, api: str, fid: str, referer: str):
    data = (await kit.fetch(f"{api}/api/file/auth/{fid}", referer=referer)).json()
    link = data.get("url") or ""
    if not link:
        raise PluginError(f"Cyberdrop: file {fid} senza indirizzo")
    return link, data.get("name") or name_from_url(link)


async def list_files(client, url: str, password: str | None = None, session=None):
    m = _RE.match(url)
    domain, kind, ident = m.group(1).lower(), m.group(2).lower(), m.group(3)
    api = f"https://api.{domain}"
    kit = kit_for(sys.modules[__name__], client, session)
    if kind == "f":
        link, name = await _file(kit, api, ident, url)
        yield RemoteFile(url=link, name=name, headers={"Referer": f"https://{domain}/"})
        return
    if session is not None and session.html and "/a/" in (session.final_url or ""):
        page = Page(session.final_url, 200, session.html, "text/html", True)
    else:
        page = await kit.fetch(url)
    folder = clean_name(title_without(page.text, "Cyberdrop")) or ident
    ids = list(dict.fromkeys(_FILE.findall(page.text)))
    log.info("Cyberdrop: album «%s», %d file", folder, len(ids))
    n = 0
    for fid in ids:
        try:
            link, name = await _file(kit, api, fid, url)
        except PluginError as e:
            log.warning("  ✗ %s: %s", fid, e)
            continue
        n += 1
        yield RemoteFile(url=link, name=name, subdir=folder, headers={"Referer": f"https://{domain}/"},
                         opts={"conflicts": "do_not_save"}, meta={"folder_from_title": True, "album": folder})
    if not n:
        raise PluginError("Cyberdrop: nessun file trovato (album vuoto o pagina cambiata)")
