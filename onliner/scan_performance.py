"""Bounded progress logging for streaming supplier scans."""
import logging
import time

log = logging.getLogger(__name__)


class ScanProgress:
    def __init__(self, stage, interval=15):
        self.stage = stage
        self.interval = interval
        self.started = self.last = time.monotonic()
        self.rows = 0
        self.matched = 0

    def tick(self):
        self.rows += 1
        # Avoid a clock call per offer; the stream is typically large.
        if self.rows % 256 == 0:
            now = time.monotonic()
            if now - self.last >= self.interval:
                self.report(now)

    def snapshot(self):
        elapsed=max(time.monotonic()-self.started,.001)
        return {'rows':self.rows,'matched_rows':self.matched,'seconds':round(elapsed,2),
                'offers_per_second':round(self.rows/elapsed,2)}

    def report(self, now=None, *, done=False):
        now = time.monotonic() if now is None else now
        elapsed = max(now - self.started, .001)
        log.info('%s %s rows=%s matched_rows=%s rate=%.1f offers/sec elapsed=%.1fs',
                 self.stage, 'done' if done else 'progress', self.rows,
                 self.matched, self.rows / elapsed, elapsed)
        self.last = now


class ModelPrefixIndex:
    """Find ordered token subsequences without scanning every model of a brand.

    The first word must match the old index. The second word is a necessary
    condition, never a sufficient one. All later words still match in order.
    """
    def __init__(self):
        self._by_first_second = {}

    def add(self, prefix, index):
        tokens = tuple(prefix.split())
        if len(tokens) < 2:
            return
        group = self._by_first_second.setdefault(tokens[0], {})
        group.setdefault(tokens[1], {}).setdefault(tokens, set()).add(index)

    def first_words(self):
        return tuple(self._by_first_second)

    def find(self, normalized):
        words = normalized.split()
        if len(words) < 2:
            return set()
        group = self._by_first_second.get(words[0], {})
        selected = set()
        for word in dict.fromkeys(words[1:]):
            for prefix, indices in group.get(word, {}).items():
                tokens = iter(words)
                if all(any(token == part for token in tokens) for part in prefix):
                    selected.update(indices)
        return selected
