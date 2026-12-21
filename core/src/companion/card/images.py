"""Pictures for the card (SPEC Part D, "The card"): fetched or cropped by the core, never loaded by
the card window itself, whose CSP allows only data: images.

- A fetched picture must be http(s), from a public address (every address the name resolves to;
  the connection goes to the address that was checked, so a second lookup can't swap it), at most
  2 MB, served as an image, and at most 3 redirects, each checked the same way.
- Whatever arrives is decoded by Pillow (JPEG, PNG, WebP or GIF only: no SVG), size-checked
  against decompression bombs, and re-encoded as a small JPEG. Nothing is written to disk.
"""

from __future__ import annotations

import base64
import http.client
import io
import ipaddress
import socket
import ssl
from typing import Callable
from urllib.parse import urljoin, urlsplit

MAX_BYTES = 2_000_000
MAX_PIXELS = 40_000_000           # a 2 MB file that decodes to more than this is a bomb
MAX_SIDE = 320                    # the card shows it at about 140 px: twice that for sharp HiDPI
MAX_REDIRECTS = 3
TIMEOUT_S = 6.0
FORMATS = {"JPEG", "PNG", "WEBP", "GIF"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"


class ImageError(ValueError):
    pass


def public_address(host: str, resolve: Callable = socket.getaddrinfo) -> str:
    """The address to connect to for `host`, if every address it resolves to is public."""
    try:
        infos = resolve(host, None, 0, socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise ImageError(f"couldn't find {host}") from exc
    addrs = []
    for info in infos:
        raw = info[4][0].split("%", 1)[0]
        ip = ipaddress.ip_address(raw)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise ImageError("that picture is on a private or local address")
        addrs.append(str(ip))
    if not addrs:
        raise ImageError(f"couldn't find {host}")
    return addrs[0]


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to a checked address, with the name kept for the certificate and SNI."""

    def __init__(self, host: str, ip: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedPlain(http.client.HTTPConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


def _connect(scheme: str, host: str, ip: str, port: int):
    cls = _Pinned if scheme == "https" else _PinnedPlain
    return cls(host, ip, port, TIMEOUT_S)


def fetch(url: str, resolve: Callable = socket.getaddrinfo, connect: Callable = _connect) -> bytes:
    """The picture's bytes, or ImageError saying why not."""
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ImageError("only web pictures (http or https) can be shown")
        if parts.username or parts.password:
            raise ImageError("that picture's address has a password in it")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        ip = public_address(parts.hostname, resolve)
        conn = connect(parts.scheme, parts.hostname, ip, port)
        try:
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            conn.request("GET", path, headers={"User-Agent": UA, "Accept": "image/avif,image/webp,image/*;q=0.8",
                                                "Host": parts.netloc.rsplit("@", 1)[-1]})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
                url = urljoin(url, resp.getheader("Location"))
                continue
            if resp.status != 200:
                raise ImageError(f"the picture's site answered {resp.status}")
            kind = (resp.getheader("Content-Type") or "").split(";")[0].strip().lower()
            if not kind.startswith("image/") or "svg" in kind:
                raise ImageError("that address isn't a picture")
            size = resp.getheader("Content-Length")
            if size and size.isdigit() and int(size) > MAX_BYTES:
                raise ImageError("that picture is too big")
            data = resp.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ImageError("that picture is too big")
            return data
        except (OSError, http.client.HTTPException) as exc:
            raise ImageError("couldn't download the picture") from exc
        finally:
            conn.close()
    raise ImageError("the picture's address redirected too many times")


def data_url(raw: bytes) -> str:
    """Decode, check and re-encode a picture as a small JPEG data URL."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in FORMATS:
                raise ImageError("that isn't a picture I can show")
            w, h = probe.size
            if w * h > MAX_PIXELS or w < 1 or h < 1:
                raise ImageError("that picture is too big")
            probe.seek(0)
            img = probe.convert("RGBA") if probe.mode in ("RGBA", "LA", "P") else probe.convert("RGB")
    except ImageError:
        raise
    except Exception as exc:                 # Pillow raises many kinds for a broken file
        raise ImageError("that picture couldn't be read") from exc
    return from_image(img)


def from_image(img) -> str:
    """A PIL image (a crop of the screen, or a decoded download) as a small JPEG data URL."""
    from PIL import Image
    if img.mode == "RGBA":
        flat = Image.new("RGB", img.size, (255, 255, 255))
        flat.paste(img, mask=img.split()[3])
        img = flat
    elif img.mode != "RGB":
        img = img.convert("RGB")
    img = img.copy()
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def from_url(url: str, **kw) -> str:
    return data_url(fetch(url, **kw))
