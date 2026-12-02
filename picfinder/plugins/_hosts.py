"""Siti di immagini usati da forum e raccolte (imx.to, pixhost, imagebam, imagevenue, imgbox, …).

Due modi per arrivare all'immagine intera, come facevano i template EPF:
  1. dalla miniatura, cambiando l'indirizzo  (imx.to/u/t/… → imx.to/u/i/…, pixhost thumbs → images, …)
  2. dalla pagina del sito di immagini: si apre e si prende l'immagine grande (og:image o il tag dell'immagine)
"""
from __future__ import annotations

import html as _html
import re
from urllib.parse import urljoin, urlsplit

from ..core import PluginError
from ..logs import log
from ._gallery import is_image

# miniatura → immagine intera (senza aprire pagine)
_THUMB_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^https?://(?:image\.|t\.)?imx\.to/(?:u/)?t/(.+)$", re.I), r"https://imx.to/u/i/\1"),
    (re.compile(r"^https?://imx\.to/upload/small/(.+)$", re.I), r"https://imx.to/u/i/\1"),
    (re.compile(r"^https?://t(\d+)\.pixhost\.([^/]+)/thumbs/(.+)$", re.I), r"https://img\1.pixhost.\2/images/\3"),
    (re.compile(r"^https?://(?:www\.)?acidimg\.cc/upload/small/(.+)$", re.I), r"https://i.acidimg.cc/i/\1"),
    (re.compile(r"^(https?://[^/]+/images)/small(?:-medium)?/(.+)$", re.I), r"\1/big/\2"),
    (re.compile(r"^(https?://(?:www\.)?[^/]+/upload)/small/(.+)$", re.I), r"\1/big/\2"),
    (re.compile(r"^(https?://[^/]+/data_server_[^/]+/[^/]+/)small/small_(.+)$", re.I), r"\1big/\2"),
    (re.compile(r"^https?://(thumbsnap\.com)/t/(.+)$", re.I), r"https://\1/i/\2"),
    (re.compile(r"^(https?://[^/]+/[^\"]+)\.(?:md|th)(\.[a-z0-9]{3,4})$", re.I), r"\1\2"),   # Chevereto (jpg, ibb)
    (re.compile(r"^(https?://(?:www\.)?)pixxxels(\.cc/.+)$", re.I), r"\1postimg\2"),
]

# pagine dei siti di immagini da aprire per trovare l'immagine intera
_PAGE_HOSTS = re.compile(
    r"^https?://(?:www\.)?(?:imagebam\.com/(?:image|view)/|imagetwist\.com/[a-z0-9]+|imagehaha\.com/[a-z0-9]+|"
    r"[^/]*imagevenue\.com/|imgbox\.com/[A-Za-z0-9]+$|ibb\.co/|turboimagehost\.com/p/|vipr\.im/|"
    r"postimg\.cc/|pimpandhost\.com/image/|imagetwist\.com/|imgspice\.com/|pixhost\.[^/]+/show/|"
    r"[^/]+/img-[a-z0-9]+\.html|[^/]+/[\da-z]{12}(?:/[^/?#]*)?$)", re.I)

_OG = re.compile(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', re.I)
_OG2 = re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', re.I)
_MAIN_IMG = re.compile(
    r'<img[^>]+(?:id=["\'](?:img|image|main-image|show_image|imgpreview)["\']|'
    r'class=["\'][^"\']*\b(?:pic|main-image|image-show|centred|img-responsive)\b[^"\']*["\'])[^>]*>', re.I)
_SRC = re.compile(r'\b(?:data-src|src)=["\']([^"\']+)["\']', re.I)
_DOWNLOAD = re.compile(r'<a[^>]+(?:id=["\']download["\']|download)[^>]+href=["\']([^"\']+)["\']', re.I)


def from_thumb(url: str) -> str:
    """Indirizzo dell'immagine intera partendo dalla miniatura, oppure "" se non si sa."""
    for rx, rep in _THUMB_RULES:
        if rx.match(url):
            out = rx.sub(rep, url)
            if out != url:
                return out
    return ""


def is_host_page(url: str) -> bool:
    return bool(_PAGE_HOSTS.match(url)) and not is_image(url)


def _clean(u: str, base: str) -> str:
    return urljoin(base, _html.unescape(u.strip()))


def image_in_page(html: str, base: str) -> str:
    """L'immagine grande in una pagina di un sito di immagini."""
    for tag in _MAIN_IMG.findall(html):
        m = _SRC.search(tag)
        if m and not re.search(r"/(?:th|thumbs?|small)/|\.th\.|_t\.", m.group(1)):
            return _clean(m.group(1), base)
    m = _DOWNLOAD.search(html)
    if m and is_image(m.group(1).split("?")[0]) or (m and "dl=1" in m.group(1)):
        return _clean(m.group(1), base)
    m = _OG.search(html) or _OG2.search(html)
    if m:
        u = _clean(m.group(1), base)
        return from_thumb(u) or u
    return ""


async def resolve(kit, link: str, thumb: str = "", referer: str = "") -> str:
    """Immagine intera per un link (pagina del sito di immagini) e/o la sua miniatura. "" se non trovata."""
    if is_image(link) and not from_thumb(link):
        return link
    if thumb:
        full = from_thumb(thumb)
        if full:
            return full
    full = from_thumb(link)
    if full:
        return full
    if not link or not is_host_page(link):
        return ""
    try:
        page = await kit.fetch(link, referer=referer or None)
    except PluginError as e:
        log.debug("  pagina dell'immagine non aperta %s: %s", link, e)
        return ""
    img = image_in_page(page.text, page.url)
    if not img and "op=view" not in page.text and re.search(r'name=["\']op["\']', page.text):
        # siti «XFileSharing»: un modulo «continua» prima dell'immagine
        fields = dict(re.findall(r'<input[^>]+type=["\']hidden["\'][^>]+name=["\']([^"\']+)["\'][^>]+value=["\']([^"\']*)',
                                 page.text, re.I))
        if fields:
            from urllib.parse import urlencode
            try:
                page = await kit.fetch(page.url, "POST", data=urlencode(fields), referer=page.url,
                                       headers={"Content-Type": "application/x-www-form-urlencoded"})
                img = image_in_page(page.text, page.url)
            except PluginError:
                pass
    return img


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")
