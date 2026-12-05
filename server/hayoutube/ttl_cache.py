"""Answers kept for a while: the same search asked again within TTL_S is not asked of YouTube."""
import threading
import time

TTL_S = 600


class TTLCache:
    def __init__(self, ttl_s=TTL_S, clock=time.time):
        self.ttl_s = ttl_s
        self._clock = clock
        self._items = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            item = self._items.get(key)
            if item and self._clock() - item[0] < self.ttl_s:
                return item[1]
            return None

    def put(self, key, value):
        now = self._clock()
        with self._lock:
            # Expired entries go on every write, or a long-running server keeps every query it heard.
            for k in [k for k, (at, _) in self._items.items() if now - at >= self.ttl_s]:
                del self._items[k]
            self._items[key] = (now, value)

    def __len__(self):
        return len(self._items)
