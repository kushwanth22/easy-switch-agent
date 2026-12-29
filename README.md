# Easy Switch Agent

Give it a phone bill. **One agent** reads it, compares plans and promos, and recommends switching, staying, or passing the case to a person.

This is a from-scratch demo. The carriers, plans, prices and bills are fictional, and it contains no employer code or data.

## Design

```mermaid
flowchart LR
    B[Bill + request] --> R[Redact private details]
    R --> A
    subgraph H[Harness: limits, checks, trace]
        A[One agent] <--> T[Six tools]
    end
    T <--> D[(SQL catalog)]
    H --> O[Switch / Stay / Hand off]
```

**The model decides. Code checks.** The model reads the bill, works out what the customer needs, and chooses which plans and promos to compare. Code does all the price math and rejects anything that breaks a rule.

| Earlier design | This version | Why |
|---|---|---|
| Several agents or services in a fixed order | One agent, six tools | The steps share the same context, so handoffs added cost without adding ability |
| Graph database and GraphRAG for promos | Seven SQL tables, one eligibility query | The relationships are known and only a few joins deep |
| Separate tool server (MCP) | Python functions | There is only one consumer |

I would add these back for a reason: more agents if evals show one agent losing track or needing separate permissions, a graph if relationships become deep or unpredictable, and MCP when a second app needs the tools.

## What the harness does

| Risk | Protection |
|---|---|
| Misread bill | Every amount must appear on the bill, and the parts must add up to the total |
| Invented savings | Dollar amounts in the answer must match the quote |
| Wrong promo | Eligibility is checked again in SQL when the quote is built |
| Ignored customer need | Only plans from the latest search can be quoted or recommended |
| Hidden bad news | Price increases, promo conditions, lost hotspot data and phone balances are added by code |
| Endless loop or runaway cost | Step, token and repeated-call limits |
| Instructions hidden in a bill | The tools cannot apply an ineligible promo or change a price |
| Private data | Labelled names, addresses and account numbers, plus emails and phone numbers, are removed before the model or trace sees them |
| Any other failure | The case goes to a person |

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# No API key: a rule-based stand-in, not an LLM
python -m easyswitch bills/family.txt --model offline

# Live agent
export ANTHROPIC_API_KEY=...
python -m easyswitch bills/family.txt --ask "I need at least 30 GB of hotspot"
```

The default model is `claude-sonnet-5-6`. Set `EASYSWITCH_MODEL` to change it.

## Test it

```bash
pytest                                      # scripted bad behavior against the harness
python -m evals.run --model offline         # checks the tools and expected answers
python -m evals.run --model claude --runs 3 # measures the real agent
```

CI runs the first two. They show that the code works, **not** how well the LLM performs. Only the live eval shows that.

## Code

| File | Job |
|---|---|
| `easyswitch/harness.py` | Agent loop, limits, redaction, trace |
| `easyswitch/tools.py` | Tools, checks and price math |
| `easyswitch/catalog.py`, `schema.sql` | SQL queries and data |
| `easyswitch/models.py` | Claude adapter and offline stand-in |
| `evals/` | Seven cases with expected answers |

## Known limits

- Demo plan prices include taxes and fees, so they compare directly with the bill. A real catalog would need tax estimates by location.
- Bills are text files. PDFs and photos would need a text extraction step first.
- Redaction uses patterns, so it can miss private details in unusual formats.
- The number check confirms that an amount is in the quote, not that the sentence describes it correctly.
- The catalog is an in-memory SQLite database. The eligibility query uses `json_each`, which would become `ANY(...)` in Postgres.
