# ADR-0008: Fare-rule search: pgvector, section chunks, vector search by default (measured)

**Status:** Accepted

## Context

The AI agent (Step 3b) must answer questions such as "can I get my money back on a Monsoon Air Saver ticket?" from the airlines' fare rules, with a citation, and must say "not in the rules" instead of inventing one. We need to decide where the vectors live, how the rules are split, which search method to use, and how to know it works.

## Decision

- **Rule book:** 10 synthetic markdown documents (two fictional airlines × Saver/Flexi, plus rules for all fares), each with `airline` and `fare` metadata.
- **Chunks: one per `##` section** (53 in total), with the airline, fare and section title written into the searchable text ("Monsoon Air Saver fare. Baggage allowance. ..."). One topic per section: a section mixing sports equipment and musical instruments retrieved badly, so it was split in two.
- **Embeddings:** all-MiniLM-L6-v2 on onnxruntime (CPU, 384 dimensions), the same model in every mode. Downloaded once and **verified against a pinned SHA-256** before use.
- **Stores, one interface:**
  - local mode: NumPy cosine similarity + BM25 (keyword ranking) in memory;
  - full mode: PostgreSQL with **pgvector** (HNSW index, cosine) + PostgreSQL full-text search (GIN index, English stemming), in the agent's own database.
  - Filters by airline and fare are a `WHERE` clause next to the vector search.
- **Three methods, one evaluation:** keyword, vector, and hybrid (reciprocal rank fusion of the two lists, k = 60). The labelled set has 45 everyday questions, 14 exact-term questions ("MEDIF", "100 Wh") and 6 questions the rules don't cover.

  | Method | Everyday hit@1 | Exact terms hit@1 | All hit@1 | All hit@5 | MRR |
  |---|---|---|---|---|---|
  | keyword | 60% | 100% | 69% | 95% | 0.79 |
  | **vector** | **96%** | **100%** | **97%** | **100%** | **0.98** |
  | hybrid | 91% | 100% | 93% | 100% | 0.96 |

- **Default: vector search**, because it measured best. Hybrid was the plan, but on this corpus the keyword list mostly adds noise (e.g. "carry-on" matches unrelated sections), while short sections with their context written in let the embedding capture rare terms too. Down-weighting keywords helped a little (95% at weight 0.3) but never beat vector-only, and tuning on 59 questions would overfit. Keyword and hybrid stay implemented and measured, ready if the corpus changes.
- **"Not in the rules":** below a best similarity of 0.3, search returns nothing. Measured: answerable questions go down to about 0.23 before the fix above and unrelated ones up to 0.48, so no threshold separates them perfectly. 0.3 refuses only clearly unrelated questions (2 of 6). The agent must also answer only from cited sections or decline: the threshold is the first guard, not the only one.
- CI fails if quality drops (vector hit@1 ≥ 90%, hit@5 = 100%, no answerable question refused) and publishes the evaluation table on every run. The same test runs against real pgvector in CI.

## Consequences

- One database to run, secure and back up; rules can later be joined with bookings in SQL (for example, the fare of a passenger's booking).
- The rules are re-indexed at startup (53 sections, under a second). A large or frequently edited corpus would need incremental indexing.
- The evaluation set is small and written by the same person as the rules; the numbers show relative quality, not a production guarantee.
- pgvector filters after the HNSW scan; with highly selective filters it can return fewer results than asked. Fine at this size; pgvector's iterative index scans address it at scale.

## Alternatives considered

- **ChromaDB:** simple for prototypes, but a second database next to PostgreSQL, and no SQL joins with booking data.
- **Dedicated vector database (Qdrant, Pinecone):** worth it at hundreds of millions of vectors; far too much for 53 sections.
- **Fixed-size chunks (e.g. 1,000 characters):** cut rules in half and mix topics; sections are the natural unit of a rule book.
- **Hybrid search as the default:** the textbook choice; on this data it measured lower at rank 1 and equal in the top 5.
