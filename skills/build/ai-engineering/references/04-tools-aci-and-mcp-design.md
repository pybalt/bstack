# 04 — Tools, ACI Design & MCP Tool-Budget Discipline

Tool definitions are part of the prompt and govern both KV-cache efficiency and agent reasoning accuracy. Design tools as an **Agent-Computer Interface (ACI)** built for LLM ergonomics, not as raw machine-to-machine RPC mirrors.

---

## 1. The Active Tool-Count Ceiling (`<= 20–30` Tools)

Attaching every available MCP server or internal API unconditionally triggers catastrophic selection and parameter degradation:

| Active Tool Count | Single-Turn Selection Accuracy | Failure Profile |
| :--- | :--- | :--- |
| **`< 30` tools** | **`90%–96%`** | Reliable selection; low pre-prompt overhead |
| **`30–50` tools** | **`85%–90%`** | Rising schema confusion between overlapping verbs |
| **`100+` tools** | **`< 70%`** (collapsing to **`13%–15%`** on uncurated multi-step registries) | **`60%–75%`** of failures are **parameter mismatches**, not wrong tool names |

- **Pre-Prompt Token Tax:** Connecting `5–6` uncurated MCP servers burns **`30k–55k` tokens** before User Turn 1, accelerating Context Rot and inflating input spend on every turn.
- **Hard Architectural Cap:** Keep active tool definitions **`<= 20–30`** per agent context.

### Scaling Past 30 Tools Without Blowing the Budget

1. **Deferred Discovery (`ToolSearch` / RAG-MCP):** Expose `1` lightweight search tool (`tool_search(query)`) that retrieves only the top `3–5` relevant tool schemas into a scoped task context.
2. **Domain-Routed Sub-Agents:** Route incoming intent at L0 to a specialist agent owning only its `8–15` domain tools (e.g., `billing_agent`, `shipping_agent`).
3. **Session-Boundary LRU Gateway:** Load hot tools via an LRU registry **between sessions** (never mutate the `tools` prefix mid-session via `tools/list_changed`, which busts KV-cache from byte 0; see `03-context-caching-and-decoding.md`).

---

## 2. Workflow-Level Tools Over 1:1 REST Wrappers

**Anti-pattern (`ai/raw-api-tool-wrapper`):** Auto-generating one LLM tool per internal REST/CRUD endpoint (`list_users`, `list_events`, `get_free_slots`, `create_event`). This forces `4+` brittle multi-turn chains, multiplies latency, and triggers hallucinated ID passing between calls.

### Consolidation & Namespacing Rules

- **Expose Workflow-Level Actions:** Collapse multi-step internal RPC sequences into a single semantic tool (`calendar_schedule_meeting` or `orders_cancel_with_refund`) that performs lookup, validation, and atomic execution server-side.
- **Strict Service Namespacing:** Prefix every tool with `<domain>_<verb_noun>` (`tickets_search`, `billing_issue_refund`, `docs_fetch_section`) so overlapping tool names never collide across servers.
- **Semantic Arguments Over Opaque Internal Keys:** Accept human/domain identifiers (`customer_email`, `order_number`, ISO-8601 `date`) alongside validated IDs so the model is not forced to juggle raw UUID strings needlessly.

---

## 3. ACI Contract: Pagination, Format Modes & Poka-Yoke Errors

Every tool exposed to an agent MUST enforce four structural invariants:

### 3.1 Token-Efficient `response_format`

Support `response_format: "concise" | "detailed"` (defaulting strictly to **`"concise"`**):
- **`"concise"` (default):** Return only decision-relevant fields (title, status, key metric, short excerpt) — strip internal UUIDs, audit timestamps, nested metadata blobs, and empty arrays.
- **`"detailed"`:** Return full identifiers and nested records only when the agent explicitly needs downstream write handles.

### 3.2 Hard Pagination & Payload Truncation Caps

Never let a single tool call dump an unbounded table, raw log file, or multi-megabyte JSON payload into context (`ai/unbounded-tool-payload`).
- Enforce a default bounded page size (`limit=20–50`, hard server max `limit=100`).
- Enforce a **soft payload cap** (`<= 25k` chars / `~6k` tokens per tool response; tighter `<= 8k` chars for multi-step loops).
- When truncated, return explicit metadata: `truncated: true`, `returned_count`, `total_count`, `next_cursor`, and a **refinement hint** (`"Narrow results with status='open' or created_after='2026-01-01'"`).

### 3.3 Poka-Yoke Input Validation & Non-Existent ID Defense

In `tau-bench`, function-calling agents emit an average of **`0.46` calls with non-existent IDs** per task episode. Make wrong tool calls structurally hard to construct and easy to recover from:
- Use **strict JSON Schema enums, regex patterns, and bounded integer ranges** (`minimum`, `maximum`, `additionalProperties: false`).
- Require unambiguous canonical formats: **ISO-8601 dates** (`YYYY-MM-DD`), **explicit timezones** (`UTC`), **absolute paths**, and explicit units (`timeout_ms`, `amount_cents`).
- Validate every referenced entity ID against live backing state BEFORE executing side effects.

### 3.4 Actionable Self-Correcting Error Messages

Never return opaque `HTTP 400 Bad Request`, `null`, or raw stack traces. Return structured, compact recovery instructions so the model self-corrects on the next turn:

```json
{
  "ok": false,
  "error_code": "UNKNOWN_ORDER_ID",
  "message": "Order 'ORD-9999' does not exist for customer 'cust_42'.",
  "hint": "Call orders_list(customer_id='cust_42', status='open') to fetch valid order_ids before retrying."
}
```

---

## 4. Copy-Ready ACI Tool Schema Blueprint

```json
{
  "name": "orders_search",
  "description": "Search customer orders by status or date window. Returns concise summaries by default; use response_format='detailed' only when line-item IDs are needed for refunds or edits.",
  "input_schema": {
    "type": "object",
    "additionalProperties": false,
    "properties": {
      "customer_id": {
        "type": "string",
        "pattern": "^cust_[a-zA-Z0-9]+$",
        "description": "Verified customer ID returned by customers_lookup."
      },
      "status": {
        "type": "string",
        "enum": ["open", "shipped", "delivered", "cancelled", "refunded"],
        "description": "Optional order status filter."
      },
      "created_after": {
        "type": "string",
        "pattern": "^\\d{4}-\\d{2}-\\d{2}$",
        "description": "Inclusive start date in ISO-8601 YYYY-MM-DD (UTC)."
      },
      "response_format": {
        "type": "string",
        "enum": ["concise", "detailed"],
        "default": "concise"
      },
      "limit": {
        "type": "integer",
        "minimum": 1,
        "maximum": 50,
        "default": 20
      },
      "cursor": {
        "type": "string",
        "description": "Opaque pagination token from previous response's next_cursor."
      }
    },
    "required": ["customer_id"]
  }
}
```

---

## 5. Boundary: MCP & Tool Security

This reference covers **tool usability, token economy, and parameter reliability**. For adversarial MCP threats — including tool-description prompt injection, SHA-256 rug-pull definition pinning, server allowlisting, OAuth/IAM delegation, CaMeL capability isolation, and OWASP Agentic `ASI01`–`ASI10` threat modeling — load **`security`**.
