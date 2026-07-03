# n8n-nodes-token-opt

n8n community node for [token-opt](https://github.com/FreshAssad/token-opt): **locally and deterministically compress text, documents, and data — and count tokens / estimate cost — before your workflow sends anything to an LLM.**

Typical wiring:

```
Webhook / IMAP / Drive  →  token-opt (Compress)  →  OpenAI / Anthropic / any LLM node
```

The node feeds each item to the `token-opt` CLI over stdin and returns the machine-readable result (`output`, `before_tokens`, `after_tokens`, `pct_saved`, `category`, `notes`) as the item's JSON — pipe `{{$json.output}}` straight into your LLM node and keep the savings numbers for logging.

## ⚠️ Self-hosted only

This node shells out to the `token-opt` executable, so it works on **self-hosted n8n** (Docker, VM, bare metal). It cannot run on n8n Cloud, which forbids spawning external processes.

Requirements on the n8n host:

1. **token-opt** installed and on `PATH` (or set *Options → Executable Path*):
   ```bash
   pipx install token-opt        # recommended
   # optional extras: token-opt[doc] for PDF/DOCX, token-opt[code] for source code
   ```
2. Node.js ≥ 18 (already true for any current n8n).

Or build everything into one image with the bundled [`docker/Dockerfile`](docker/Dockerfile).

## Install the node

```bash
# n8n UI: Settings → Community Nodes → Install → n8n-nodes-token-opt
# or on the host:
npm install n8n-nodes-token-opt
```

## Operations

| Operation | What it does | Key fields in the result |
|---|---|---|
| **Compress** | Auto-detect (or force doc/data/code/email/transcript/generic) and deterministically shrink the content | `output`, `before_tokens`, `after_tokens`, `pct_saved`, `category`, `notes` |
| **Count Tokens** | Token count for the chosen model (exact for GPT via tiktoken; Claude offline = labelled estimate) | `tokens`, `exact`, `qualifier`, `method` |
| **Estimate Cost** | Input-cost estimate, optionally across several models (`compare`) and projected monthly | `rows[]` with `tokens`, `input_rate`, `input_cost`, `monthly_cost` |

Input comes from a **text field** (use an expression) or a **binary property** (e.g. a PDF downloaded by a previous node — the CLI sniffs PDF/DOCX/HTML from the bytes).

Honesty notes, same as the CLI: savings depend entirely on the content — "already clean" input yields ~0% and that is a *result*, not an error; offline Claude counts are estimates unless you enable *Use Provider API* (needs `ANTHROPIC_API_KEY` in the n8n environment); the lossy prose summarizer only runs when you explicitly pick it.

## Example: shrink a webhook payload before Claude

1. **Webhook** node receives `{ "records": [...] }` (bulky JSON).
2. **token-opt** node — Operation *Compress*, Mode *Data*, Text `{{ JSON.stringify($json) }}`.
3. **Anthropic** node — prompt uses `{{ $json.output }}` (now TOON, typically 40–60% fewer tokens on uniform arrays).
4. Optional **IF** node on `{{ $json.pct_saved }}` to log savings.

## Development & testing

```bash
cd integrations/n8n-nodes-token-opt
npm install     # dev-only: n8n-workflow for structure validation
npm test        # node:test — pure unit tests + integration against the real CLI
```

The test suite covers: CLI argv construction per operation/mode, real end-to-end runs (count, JSON→TOON, auto-detect, cost compare), clean error propagation (invalid JSON, missing executable), node description sanity against `n8n-workflow`, and the package manifest.

**Not covered here (manual checklist):** running inside a live n8n instance. To verify:
1. Build the Docker image above and open http://localhost:5678.
2. Settings → Community Nodes → install `n8n-nodes-token-opt` (or mount this folder and set `N8N_CUSTOM_EXTENSIONS`).
3. Create the 4-node example workflow above; execute; confirm `pct_saved` appears and the LLM node receives `output`.

## License

MIT, same as token-opt. (The optional PyMuPDF backend the CLI can use is AGPL-3.0 — see the main README.)
