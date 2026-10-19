# EAO Headroom Tool Compressor

Hermes hook for reducing large model-bound tool results through the independent
EAO Headroom sidecar on `127.0.0.1:8788`.

## Safety posture

- Fail-open on timeout, HTTP error, parse error, or no measured token savings.
- One-second default timeout.
- Compression model is materialized by `scripts/resolve-hermes-model-tiers.py` from the configured `compression_tier` (default `BALANCED`); this plugin contains no concrete model product ID.
- If no materialized `compression_model` is available, the hook fails open and preserves the original tool result.
- Minimum 12,000 characters before Headroom is called.
- Terminal/execute_code are skipped because RTK owns terminal compression.
- Memory, Skill, direct file read/write tools, and exact `wiki_read_page` results are skipped for exact fidelity; authoritative Wiki page bodies must not be semantically summarized before a Skill reads them.
- System prompts, user prompts, Memory, and Skill content are never sent.
- Only marker-free `/v1/compress` output is eligible to replace the tool result.

The Headroom service is independently supervised by macOS launchd and is
separate from the EAO Model Gateway. If the sidecar is unavailable, Hermes
continues with the original tool result.
