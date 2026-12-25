"""Bounded process-local cache of pure, name-derived discovery payloads.

No supplier, freshness, prices, learned rules or match decisions live here.
JSON copies isolate consumers from accidentally mutating the cached value.
"""
import json
import sys


class NameMemo:
    MAX_ENTRIES = 200_000
    MAX_NAME = 1000

    def __init__(self, budget):
        self.budget = budget
        self.version = None
        self.entries = {}
        self.estimated_bytes = 0

    def bind(self, version):
        if self.version != version:
            self.entries.clear()
            self.estimated_bytes = 0
            self.version = version

    def get(self, name):
        value = self.entries.get(name)
        return json.loads(value) if value is not None else None

    def put(self, name, payload):
        # Stop admitting on a full cache instead of evicting every entry during
        # a sequential scan larger than the budget. Repeated scans can still
        # reuse the admitted names. Deploy/restart flushes everything.
        if not self.budget or len(name) > self.MAX_NAME or name in self.entries:
            return
        if len(self.entries) >= self.MAX_ENTRIES or self.estimated_bytes >= self.budget:
            return
        value = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        # Include a conservative per-entry allowance for mapping overhead.
        size = sys.getsizeof(name) + sys.getsizeof(value) + 128
        if self.estimated_bytes + size > self.budget:
            return
        self.entries[name] = value
        self.estimated_bytes += size
