# Layered image integration provenance

Status: `EXTERNAL_RESOURCE_UNAVAILABLE`

The test module imports `data.plugins.astrbot_plugin_image_processor`, but the
plugin source is an ignored local runtime artifact. Repository-wide history,
branches, tags, reflogs, unreachable objects, and audit worktrees contain no
matching plugin source or manifest. The observed local runtime copy is not a
version-controlled test resource and is intentionally not copied here.

Consequences:

- `tests/unit/test_layered_image_understanding.py` remains an external
  integration test and is not part of the B1 V2 core manifest.
- Its collection status is `NOT_RUN` while the resource is unavailable.
- No fake, skip, xfail, or import-time bypass is used.
- A future activation requires a separately approved, version-controlled
  plugin snapshot with source commit/tag, license, and SHA-256 provenance.
