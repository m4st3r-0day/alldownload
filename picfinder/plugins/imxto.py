"""imx.to: gallerie «/g/<id>» → immagini intere (dalla miniatura «/u/t/…» si passa a «/u/i/…»).

Codice nostro, dalle regole del template EPF n. 480. Pagine della galleria «?page=N». Cartella: titolo della galleria.
"""
from __future__ import annotations

import html as _html
import re
import sys
from urllib.parse import urljoin

from ..core import PluginError, RemoteFile
from ..logs import log
from ._gallery import title_without
from ._hosts import from_thumb
from ._kit import Page, clean_name, kit_for, name_from_url

NAME = "imx.to"
PREFERRED = True
ACCEPTS_SESSION = True
NEEDS_BROWSER = False
TESTED = ""
DELAY = (1.0, 4.0)
MAX_PAGES = 100

_GALLERY = re.compile(r"^https?://(?:www\.)?imx\.to/g/([A-Za-z0-9]+)", re.I)
_THUMB = re.compile(r'''["'](https?://(?:image\.|t\.)?imx\.to/(?:u/)?t/[^"']+)["']''', re.I)


def match(url: str) -> bool:
    return bool(_GALLERY.match(url))


async def list_files(client, url: str, password: str | None = None, session=None):
    gid = _GALLERY.match(url).group(1)
    kit = kit_for(sys.modules[__name__], client, session)
    base = f"https://imx.to/g/{gid}"
    todo, seen, out, folder = [base], set(), [], ""
    while todo and len(seen) < MAX_PAGES:
        u = todo.pop(0)
        if u in seen:
            continue
        seen.add(u)
        if session is not None and session.html and len(seen) == 1:
            page = Page(u, 200, session.html, "text/html", True)
        else:
            page = await kit.fetch(u)
        folder = folder or clean_name(title_without(page.text, "imx.to", "IMX.to")) or gid
        for t in _THUMB.findall(page.text):
            full = from_thumb(_html.unescape(t))
            if full and full not in out:
                out.append(full)
        for h in re.findall(r'href=["\']([^"\']*[?&]page=\d+[^"\']*)["\']', page.text):
            p = urljoin(base, _html.unescape(h))
            if p.startswith(base) and p not in seen and p not in todo:
                todo.append(p)
    log.info("imx.to: galleria «%s», %d immagini", folder, len(out))
    if not out:
        raise PluginError("imx.to: nessuna immagine trovata (galleria vuota o pagina cambiata)")
    for full in out:
        yield RemoteFile(url=full, name=name_from_url(full), subdir=folder, headers={"Referer": base},
                         meta={"folder_from_title": True, "album": folder})
