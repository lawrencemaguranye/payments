# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

static HTML/CSS — the user's explicit answer when offered static, Astro, or Next.js for the marketing site. No build step, no dependencies. (The product itself is a Python CLI; this section governs the marketing surface only.)

## Users

Primary: payments and switch operations engineers who run Postilion environments at banks and processors — the people paged when transactions fail, and who currently answer questions by grepping vendor PDFs, CHM help files, and their team's own accumulated runbooks.

*Inferred, not user-confirmed:* the brief's audience field was left as a placeholder. This audience is derived from the codebase (Postilion payment-switch domain, CHM/PDF vendor-doc parsers, an internal `runbooks/` corpus ranked above vendor docs) rather than from a user answer. Confirm before treating as settled.

## Product Purpose

Turn a scattered corpus of Postilion documentation and internal runbooks into answers that cite their sources. The product indexes what a team already has — vendor manuals, help files, slide decks, internal runbooks — and retrieves grounded passages so an engineer troubleshooting a live issue gets a sourced answer instead of a search results page.

Success: an engineer mid-incident finds the authoritative passage faster than they would by searching the source documents, and can verify the answer against a citation.

## Positioning

Two mechanisms a general documentation search or a generic RAG wrapper could not truthfully copy:

1. **It reads the formats this domain actually ships in.** Postilion documentation arrives as Windows CHM help files and PDFs, not as a docs site. The ingest layer parses CHM (via 7z extraction and HHC table-of-contents parsing), PDF (with a table-of-contents-aware section pass), HTML, PPTX, and Markdown.
2. **A team's own runbooks outrank the vendor's manual.** Retrieval applies a configurable score boost (default 1.5×) to `runbooks/` over `docs/`, encoding the operational truth that your team's hard-won note about your environment beats the general vendor description.

## Operating Context

Runs as a local CLI (`payments`) inside the team's own environment. The corpus lives in two directories the team controls: `docs/` for vendor documentation, `runbooks/` for internal operational knowledge. Indexing is incremental — re-running reports added, updated, removed, and unchanged sources, so a corpus can grow without a full rebuild.

Embedding and vector storage are local (sentence-transformers, LanceDB on disk at `.index/`). The reasoning model is Anthropic's API, which means retrieved passages are sent to that API at answer time; the corpus itself is not uploaded.

## Capabilities and Constraints

**Built and working:**
- `payments doctor` — configuration and corpus health check
- `payments index` — incremental index build over `docs/` and `runbooks/`
- Parsers: PDF, HTML, CHM, PPTX, Markdown
- Section-aware chunking: 1000 characters with 150 overlap, never crossing a heading boundary, so a chunk carries its section title and can be cited
- Local embeddings: BAAI/bge-base-en-v1.5
- Local vector store: LanceDB, with per-source delete enabling incremental reindex
- Configurable runbook score boost (default 1.5)

**Not yet built:** there is no ask/query/answer command. The retrieval-and-answer layer is designed for (the model and the boost are configured) but absent from the CLI. Marketing copy must not describe conversational answering as shipping.

**Undecided:** licensing, pricing, deployment/hosting model, and any support offering. None exist in the repository; none may be invented.

## Brand Commitments

Product name in code: `postilion-agent`; CLI command: `payments`. No logo, wordmark, color, or typographic asset exists in the repository.

Requested register for the marketing surface: clean, precise, trustworthy. *This was the assistant's stated assumption filling an empty placeholder in the brief, not a user answer.*

## Evidence on Hand

**Real:** the source code and its verifiable mechanism — supported formats, chunking parameters, the 1.5× boost, local embedding and storage, incremental index reporting.

**Absent — must not be fabricated as real:** customers, logos, testimonials, case studies, benchmarks, latency or accuracy numbers, uptime claims, pricing, press, and team biographies. The user has authorized clearly-labeled dummy data for illustrative and proof content; it ships marked as synthetic with a replacement list, never presented as genuine traction.

## Product Principles

1. **Cite or stay quiet.** An answer's value here is its traceability to a source passage; anything the product shows should be verifiable against the corpus.
2. **The team's knowledge outranks the vendor's.** Local operational truth is weighted above general documentation, by design.
3. **Meet the corpus where it is.** Ingest the awkward formats this domain really ships (CHM, PDF, decks) rather than requiring a clean docs site.
4. **Stay in the operator's environment.** Indexing and storage are local; only retrieved context leaves at answer time.
5. **Be honest about maturity.** The ingest half works; the answering half does not exist yet. Say so.

## Accessibility & Inclusion

No product-specific requirement was established by the user. The marketing surface targets WCAG AA contrast and full keyboard operability as a baseline.
