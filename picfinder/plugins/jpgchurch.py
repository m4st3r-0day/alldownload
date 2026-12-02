"""jpg5.su / jpg6.su / jpg.church / jpg.fish… (sito Chevereto): album «/a/<nome>» e immagini «/img/<nome>».

Codice nostro, dalle regole del template EPF n. 1052:
  album    ogni immagine è nella pagina come dati JSON (dentro «data-object», scritti con %XX): si prende «url»
           (l'immagine intera, non «.md.» o «.th.»); le pagine dopo sono i link «?page=N» / «data-pagination=next»
  immagine «og:image» della pagina
Cartella: titolo dell'album.
"""
from __future__ import annotations

import html as _html
import json
import re
import sys
from urllib.parse import unquote, urljoin

from ..core import PluginError, RemoteFile
from ..logs import log
from ._gallery import title_without
from ._hosts import from_thumb, image_in_page
from ._kit import Page, clean_name, kit_for, name_from_url

NAME = "jpg (Chevereto)"
PREFERRED = True
ACCEPTS_SESSION = True
NEEDS_BROWSER = True
BROWSER_MESSAGE = "Aspetta di vedere l'album (risolvi il controllo «robot» se c'è), poi premi «Continua download»."
TESTED = ""
DELAY = (1.0, 3.0)
MAX_PAGES = 200

_SITE = re.compile(r"^https?://(?:www\.)?(jpe?g\d*\.(?:church|fish|fishing|pet|su|cr|[a-z]{2,6}))/(a|album|img|image)/([^/?#]+)",
                   re.I)
_OBJ = re.compile(r'data-object=["\']([^"\']+)["\']', re.I)
_URLENC = re.compile(r"%2C%22url%22%3A%22(https[^<>\"']+?)%22%2C", re.I)
_NEXT = re.compile(r'<a[^>]+data-pagination=["\']next["\'][^>]+href=["\']([^"\']+)["\']|'
                   r'<a[^>]+href=["\']([^"\']+)["\'][^>]+data-pagination=["\']next["\']', re.I)


def match(url: str) -> bool:
    return bool(_SITE.match(url))


def images_in(html: str) -> list[str]:
    out = []
    for raw in _OBJ.findall(html):
        try:
            obj = json.loads(unquote(_html.unescape(raw)))
        except ValueError:
            continue
        img = obj.get("image") if isinstance(obj.get("image"), dict) else obj
        u = (img or {}).get("url") or ""
        if u and u not in out:
            out.append(u)
    for enc in _URLENC.findall(html):
        u = json.loads('"' + unquote(enc) + '"') if "\\" in unquote(enc) else unquote(enc)
        u = from_thumb(u) or u
        if u not in out:
            out.append(u)
    return [u for u in out if ".th." not in u and ".md." not in u]


async def list_files(client, url: str, password: str | None = None, session=None):
    m = _SITE.match(url)
    kind = m.group(2).lower()
    kit = kit_for(sys.modules[__name__], client, session)
    first_from_browser = session is not None and bool(session.html)
    if kind in ("img", "image"):
        page = Page(url, 200, session.html, "text/html", True) if first_from_browser else await kit.fetch(url)
        img = image_in_page(page.text, page.url)
        if not img:
            raise PluginError("jpg: immagine non trovata nella pagina")
        img = from_thumb(img) or img
        yield RemoteFile(url=img, name=name_from_url(img), headers={"Referer": url})
        return
    todo, seen, imgs, folder = [url], set(), [], ""
    while todo and len(seen) < MAX_PAGES:
        u = todo.pop(0)
        if u in seen:
            continue
        seen.add(u)
        if first_from_browser and len(seen) == 1:
            page = Page(session.final_url or u, 200, session.html, "text/html", True)
        else:
            page = await kit.fetch(u, referer=url)
        folder = folder or clean_name(title_without(page.text, "JPG5", "JPG6", "jpg5.su", "jpg6.su", "JPG Church",
                                                    "jpg.church", "JPG Fish")) or m.group(3)
        for i in images_in(page.text):
            if i not in imgs:
                imgs.append(i)
        nx = _NEXT.search(page.text)
        if nx:
            nu = urljoin(page.url, _html.unescape(nx.group(1) or nx.group(2)))
            if nu not in seen:
                todo.append(nu)
    log.info("jpg: album «%s», %d immagini in %d pagine", folder, len(imgs), len(seen))
    if not imgs:
        raise PluginError("jpg: nessuna immagine trovata (album vuoto o pagina cambiata)")
    for i in imgs:
        yield RemoteFile(url=i, name=name_from_url(i), subdir=folder, headers={"Referer": url},
                         meta={"folder_from_title": True, "album": folder})
