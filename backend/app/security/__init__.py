"""Security package: a cross-cutting LEAF layer.

`security/passwords` (Argon2id hashing) is a leaf with no imports from the
app, so services may import it. `security/auth` holds only the FastAPI
session dependency and goes through `services/auth` for lookups, keeping
the layering api/security -> services -> repositories -> models intact
(no package cycle: nothing in security imports back into services/auth's
callers).
"""
