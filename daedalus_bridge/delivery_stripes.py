"""Stable, caller-unsteerable stripes for delivery-result locks."""
import hashlib
import secrets


# A per-process secret keeps the mapping stable within the process while
# whoever names targets cannot compute collisions offline; the fixed stripe
# count bounds the lock table.
_SEED = secrets.token_bytes(32)


def stripe_index(key, stripes):
    digest = hashlib.blake2b(key, digest_size=8, key=_SEED).digest()
    return int.from_bytes(digest, 'big') % stripes
