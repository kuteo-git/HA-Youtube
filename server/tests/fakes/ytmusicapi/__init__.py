"""Stands in for ytmusicapi in the contract tests, answering in YouTube Music's own shapes."""
from youtube import song, world


def _artists(s):
    return [{"name": s["artist"], "id": "UC"}]


class YTMusic:
    def search(self, query, filter=None, limit=20):
        if filter == "playlists":
            return list(world().get("search_playlists", {}).get(query, []))
        return [{"videoId": v, "title": song(v)["title"], "artists": _artists(song(v)),
                 "duration": "%d:%02d" % divmod(song(v)["duration"], 60),
                 "thumbnails": [{"url": "small"}, {"url": song(v)["thumbnail"]}]}
                for v in world().get("search_songs", {}).get(query, [])][:limit]

    def get_watch_playlist(self, videoId=None, limit=25):
        return {"tracks": [{"videoId": v, "title": song(v)["title"], "artists": _artists(song(v)),
                            "length": "%d:%02d" % divmod(song(v)["duration"], 60),
                            "thumbnail": [{"url": "small"}, {"url": song(v)["thumbnail"]}]}
                           for v in world().get("watch", {}).get(videoId, [])]}

    def get_playlist(self, playlistId, limit=100):
        if playlistId not in world().get("playlists", {}):
            raise Exception("playlist not found")
        return {"tracks": [{"videoId": v, "title": song(v)["title"], "artists": _artists(song(v)),
                            "duration_seconds": song(v)["duration"],
                            "thumbnails": [{"url": "small"}, {"url": song(v)["thumbnail"]}]}
                           for v in world()["playlists"][playlistId]]}
