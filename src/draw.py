"""The random draw. Pure functions, so anyone can re-run them and check us."""
import hashlib


def fingerprint(seed):
    """Published before the draw. It proves later that the seed never changed."""
    return hashlib.sha256(seed.encode()).hexdigest()


def order(seed, fan_ids):
    """Shuffle fans by hash(seed + fan). Same seed and same fans give the same order."""
    return sorted(set(fan_ids),
                  key=lambda fan: hashlib.sha256(f"{seed}:{fan}".encode()).hexdigest())
