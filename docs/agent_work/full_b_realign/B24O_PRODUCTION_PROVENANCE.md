# B2.4o production provenance

This record identifies the reconstructed outbound candidate by repository
content, not by a temporary patch serialization.

| File | Baseline blob | Candidate blob | Candidate SHA-256 | Audit result |
| --- | --- | --- | --- | --- |
| `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py` | `68dd40c6211bf765de30ea2895516ed0e6360130` | `aca75f600a7cad769889797ee87cfa8b795a5405` | `5FFAA62F53EB83C78BD4705ABD2D1E67005E77C4D9275280550A18667E5E53BA` | Reconstructed from audited B2.4j semantic patch; includes binary Action-frame rejection. |

The candidate blob is the reviewable source of truth. Temporary patch byte
hashes are retained only as historical evidence and are not used as the
provenance identity.
