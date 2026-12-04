from collections import OrderedDict, deque
from math import ceil
from threading import Lock
from time import monotonic

from nexus_server.problem import ApiProblem


class RateLimiter:
    def __init__(self, limit: int, max_keys: int = 2048):
        self.limit = limit
        self.max_keys = max_keys
        self.windows: OrderedDict[str, deque[float]] = OrderedDict()
        self.lock = Lock()

    def reserve(
        self,
        key: str = "",
        code: str = "api_rate_limited",
    ) -> None:
        with self.lock:
            now = monotonic()
            while self.windows:
                oldest = next(iter(self.windows.values()))
                if oldest[-1] > now - 60:
                    break
                self.windows.popitem(last=False)
            bucket = self.windows.get(key)
            if bucket is None:
                if len(self.windows) >= self.max_keys:
                    raise ApiProblem(
                        429, code, "Too many requests.", {"Retry-After": "60"}
                    )
                bucket = self.windows[key] = deque()
            while bucket and bucket[0] <= now - 60:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry = max(1, ceil(bucket[0] + 60 - now))
                raise ApiProblem(
                    429, code, "Too many requests.", {"Retry-After": str(retry)}
                )
            bucket.append(now)
            self.windows.move_to_end(key)
