"""A playlist's play order, and the one judgement about a song leaving the speaker. No HA imports."""
from __future__ import annotations

from dataclasses import dataclass
import random

# How close to its end a song must be for leaving the speaker to count as finishing it. The R1 is
# polled every 10s, so both the start and the end of a song are seen up to 10s late.
END_SLACK_S = 20


@dataclass(frozen=True)
class Track:
    video_id: str
    title: str
    artist: str
    duration_s: int
    thumbnail_url: str

    @property
    def label(self) -> str:
        return self.title or self.video_id


def tracks_from_playlist(rows) -> list[Track]:
    """The pytube server's /v3/playlist answer, as tracks. A row without an id is skipped."""
    if not isinstance(rows, list):
        return []
    return [
        Track(
            video_id=str(r["video_id"]),
            title=str(r.get("title") or ""),
            artist=str(r.get("artist") or ""),
            duration_s=int(r.get("duration_s") or 0),
            thumbnail_url=str(r.get("thumbnail_url") or ""),
        )
        for r in rows
        if isinstance(r, dict) and r.get("video_id")
    ]


def tracks_from_search(answers: list) -> list[Track]:
    """The pytube server's /v3/search answers, one per keyword, taken in turn (the first song of
    each, then the second of each, ...), each song once."""
    lists = [a.get("results") if isinstance(a, dict) and isinstance(a.get("results"), list) else [] for a in answers]
    out: list[Track] = []
    seen = set()
    for i in range(max(map(len, lists), default=0)):
        for rows in lists:
            r = rows[i] if i < len(rows) else None
            if not isinstance(r, dict) or not r.get("video_id") or r["video_id"] in seen:
                continue
            seen.add(r["video_id"])
            out.append(Track(
                video_id=str(r["video_id"]),
                title=str(r.get("title") or ""),
                artist=str(r.get("artist") or ""),
                duration_s=clock_seconds(str(r.get("duration") or "")),
                thumbnail_url=str(r.get("thumbnail") or ""),
            ))
    return out


def clock_seconds(text: str) -> int:
    """"3:56" or "1:02:03" as seconds; anything else is 0 (unknown)."""
    total = 0
    for part in text.split(":"):
        if not part.isdigit():
            return 0
        total = total * 60 + int(part)
    return total


def finished(played_s: float, duration_s: int) -> bool:
    """A song that left the speaker this far in has finished; earlier, somebody stopped it."""
    return duration_s <= 0 or played_s >= duration_s - END_SLACK_S


class PlayQueue:
    """Tracks in playlist order, walked in `order` (the identity, or a shuffle that starts with the
    song playing when it was shuffled). Positions handed out are indexes into `tracks`."""

    def __init__(self, tracks: list[Track], shuffle: bool, start: int, rng: random.Random | None = None):
        if not tracks:
            raise ValueError("a queue needs at least one track")
        self.tracks = tracks
        self._rng = rng or random.Random()
        self.order = list(range(len(tracks)))
        self.pos = min(max(start, 0), len(tracks) - 1)
        if shuffle:
            self.set_shuffle(True)

    @property
    def index(self) -> int:
        return self.order[self.pos]

    @property
    def current(self) -> Track:
        return self.tracks[self.index]

    def step(self, delta: int) -> None:
        self.pos = (self.pos + delta) % len(self.order)

    def advance(self, repeat: str) -> bool:
        """Move past a song that finished. False when the queue has run out ("off" at the end)."""
        if repeat == "one":
            return True
        if self.pos + 1 >= len(self.order) and repeat == "off":
            return False
        self.step(1)
        return True

    def jump_to(self, index: int) -> None:
        self.pos = self.order.index(index)

    def set_shuffle(self, shuffle: bool) -> None:
        current = self.index
        if shuffle:
            rest = [i for i in range(len(self.tracks)) if i != current]
            self._rng.shuffle(rest)
            self.order = [current] + rest
        else:
            self.order = list(range(len(self.tracks)))
        self.pos = self.order.index(current)

    def upcoming(self, count: int) -> list[int]:
        """The current song and those after it, in play order, wrapping round."""
        n = len(self.order)
        return [self.order[(self.pos + k) % n] for k in range(min(count, n))]
