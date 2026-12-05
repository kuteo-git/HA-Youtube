"""The household's playlists, kept by the integration and edited from the card.

A playlist is a name and an icon for the card's shelf, one or more YouTube playlists (`sources`:
with several, each play picks one at random) and the speakers it shows on (none: every speaker).
Its `id` never changes once given: scripts play it as pytube_player://playlist/<id>.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify

from .const import DOMAIN

PLAYLIST_URI = "pytube_player://playlist/"
LIST_ID = re.compile(r"[A-Za-z0-9_-]{10,}")
ENTITY_ID = re.compile(r"media_player\.[a-z0-9_]+")
DEFAULT_ICON = "mdi:playlist-music"


@dataclass(frozen=True)
class Playlist:
    id: str
    name: str
    icon: str
    sources: tuple[str, ...]
    speakers: tuple[str, ...]

    def shown_on(self, entity_id: str) -> bool:
        return not self.speakers or entity_id in self.speakers

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "sources": list(self.sources), "speakers": list(self.speakers)}


class InvalidPlaylists(ValueError):
    """The edited list cannot be saved; the message says why, in the card's language."""


def source_of(text: str) -> str | None:
    """The YouTube playlist id in a pasted link or id, or None when it names no playlist."""
    text = (text or "").strip()
    if "://" in text or text.startswith(("www.", "youtube.", "music.youtube.")):
        found = parse_qs(urlparse(text if "://" in text else "https://" + text).query).get("list")
        text = found[0] if found else ""
    return text if LIST_ID.fullmatch(text) else None


def _new_id(name: str, taken: set[str]) -> str:
    # HA's slugify names a name with no letter or digit "unknown".
    base = slugify(name) if any(c.isalnum() for c in name) else "playlist"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}_{n}", n + 1
    return key


def parse(rows: list[dict[str, Any]]) -> list[Playlist]:
    """The card's edited list, checked: a row without an id is new and is given one from its name."""
    taken = {r["id"] for r in rows if r.get("id")}
    if len(taken) != len([r for r in rows if r.get("id")]):
        raise InvalidPlaylists("Hai playlist trùng mã")
    playlists = []
    for row in rows:
        name = str(row.get("name") or "").strip()
        if not name:
            raise InvalidPlaylists("Playlist cần có tên")
        sources = []
        for link in row.get("sources") or []:
            source = source_of(str(link))
            if source is None:
                raise InvalidPlaylists(f"“{name}”: “{link}” không phải link playlist YouTube")
            if source not in sources:
                sources.append(source)
        if not sources:
            raise InvalidPlaylists(f"“{name}” cần ít nhất một link playlist")
        speakers = tuple(dict.fromkeys(str(s) for s in row.get("speakers") or []))
        if not all(ENTITY_ID.fullmatch(s) for s in speakers):
            raise InvalidPlaylists(f"“{name}”: loa không hợp lệ")
        key = row.get("id") or _new_id(name, taken)
        taken.add(key)
        icon = str(row.get("icon") or "").strip() or DEFAULT_ICON
        playlists.append(Playlist(key, name, icon, tuple(sources), speakers))
    return playlists


class PlaylistStore:
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.playlists")
        self._playlists: list[Playlist] = []
        self._listeners: list[Callable[[list[Playlist]], None]] = []

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        self._playlists = parse(saved.get("playlists", []))

    @property
    def playlists(self) -> list[Playlist]:
        return list(self._playlists)

    def get(self, playlist_id: str) -> Playlist | None:
        return next((p for p in self._playlists if p.id == playlist_id), None)

    async def async_save(self, rows: list[dict[str, Any]]) -> list[Playlist]:
        playlists = parse(rows)
        await self._store.async_save({"playlists": [p.as_dict() for p in playlists]})
        self._playlists = playlists
        for listener in list(self._listeners):
            listener(self.playlists)
        return self.playlists

    @callback
    def async_listen(self, listener: Callable[[list[Playlist]], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)
