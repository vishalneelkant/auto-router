/**
 * Fixed-window, in-memory rate limiter keyed by client address.
 *
 * Suitable for the single API container this site runs. nginx applies a second,
 * coarser limit in front of it.
 */
export function createRateLimiter({ limit, windowMs, now = Date.now, maxKeys = 10_000 }) {
  const hits = new Map();

  function prune(current) {
    for (const [key, entry] of hits) {
      if (entry.resetAt <= current) hits.delete(key);
    }
  }

  return {
    /** Records one attempt; returns whether it is allowed and seconds until the window resets. */
    take(key) {
      const current = now();
      let entry = hits.get(key);
      if (!entry || entry.resetAt <= current) {
        if (hits.size >= maxKeys) prune(current);
        // Still full: evict the oldest window so memory stays bounded under an address flood.
        if (hits.size >= maxKeys) hits.delete(hits.keys().next().value);
        entry = { count: 0, resetAt: current + windowMs };
        hits.set(key, entry);
      }
      entry.count += 1;
      return {
        allowed: entry.count <= limit,
        retryAfterSeconds: Math.max(1, Math.ceil((entry.resetAt - current) / 1000))
      };
    },
    get size() {
      return hits.size;
    }
  };
}
