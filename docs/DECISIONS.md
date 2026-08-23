# Decision log

Load-bearing decisions for the TARGET Checklist MCP server, with rationale, so a
future session (or contributor) doesn't re-litigate them. Newest first.

Format: **what** — why — status.

---

## 2026-08-22 · `mcp[cli]>=1.0` was unbounded, and mcp 2.0 broke the published package
Caught by installing the release candidate into a clean venv before uploading —
not by any test, because the project's own `.venv` holds mcp 1.28.1 and the test
suite therefore passes on a version no new user gets.
- **The break.** `server.py` imports `from mcp.server.fastmcp import FastMCP` at
  module scope. mcp 2.0 removed that module (its `mcp.server` now exposes
  `mcpserver`, not `fastmcp`). With no upper bound, a fresh install resolves to
  2.x and the package raises `ModuleNotFoundError` on import — every tool, not a
  degraded subset.
- **It is not hypothetical and not limited to the new release.** `pip install
  target-mcp` from PyPI was verified BROKEN in a clean venv on 2026-08-22: it
  installs the published 0.1.2, pulls mcp 2.0.0, and fails to import. The
  launched package has been broken for new users since mcp 2.0 shipped. Existing
  users with a pinned or older resolution are unaffected, which is exactly why
  it went unnoticed.
- **Fix:** `"mcp[cli]>=1.0,<2"`, with a comment at the constraint saying the
  bound is load-bearing and may only be lifted alongside a port to the 2.x
  server API. Pinning only the dependency that actually broke; blanket upper
  bounds on the rest would trade this failure for dependency-resolution pain.
- **Verified:** clean venv install of the 0.2.0 wheel resolves mcp 1.29.0,
  imports, and — driven over stdio as a subprocess — initializes and lists all
  11 tools. That end-to-end check, not a grep, is what makes the artifact
  trustworthy.
- **Deliberately NOT done:** porting to the mcp 2.x server API. That is a real
  piece of work with its own risk, and it should not ride along with a release
  whose job is to restore installability.
- Status: **fixed in 0.2.0**, unreleased at time of writing. Publishing 0.2.0 is
  what actually repairs `pip install target-mcp` for new users; until then PyPI's
  latest remains the broken 0.1.2.

**Lesson worth keeping:** a green test suite says the code works against the
dependency versions already in the dev venv. It says nothing about what a user
gets. Install the built artifact into a clean environment and run it before
every upload.

---

## 2026-08-22 · An operator-supplied section boundary, for the case no rule can reach
PMID 41834103 (*Br J Dermatol*, OUP) prints no "Introduction" heading AND
interposes a **"Lay summary"** box between the abstract and the unheaded
introduction. The abstract section ran 6,564 chars and ended on introduction
prose.
- **Why the automatic split could not do it:** the lay summary is ordinary
  prose. Structurally it is indistinguishable from introduction prose — only
  register and citation superscripts separate them, which are semantic cues.
  Tested: adding "lay summary" to the front-matter markers cuts INSIDE the box
  at offset 4762 and labels the box as the introduction, which is worse than not
  splitting at all. `_split_unheaded_introduction` correctly declined.
- **First fix — say so.** A long abstract (>4,000 chars) with no introduction
  anywhere now warns: "may have swallowed an unheaded introduction — check the
  boundary before scoring". Verified it fires on 41834103 and on none of the 12
  completed-paper inputs or the other 4 queued PDFs.
- **Second fix — `section_hints`.** `parse_manuscript(section_hints={'introduction':
  6543})` splits whichever section contains that offset. A human reads the paper,
  finds the boundary, and states it; the machine stops guessing.
- **Why this is not a back door:** a hint NEVER edits the text, so `text_sha256`
  is unchanged and a hinted parse is the same document — asserted by test. The
  hinted section carries an empty heading, like any unheaded section, so the
  Location column cannot claim a heading the paper does not print. Hints raise
  rather than pass silently on an unknown section name, an out-of-range offset,
  an offset in no section, or a section the detector ALREADY found — that last
  guard is what stops a hint from quietly overriding real detection.
- **Harness:** `bin/scaffold.py --hint introduction=6543`, and the same flag on
  `bin/finalize.py`, which re-parses at submit time — a mismatch between the two
  would render a Location column that does not correspond to what was scored.
- Status: done, 57 tests (4 new). Unreleased; rides with the other ingest fixes.

---

## 2026-08-22 · A heading whose leading capital was stranded by PDF glyph positioning
Parsing PMID 42061686 (*J Infect*, Elsevier) warned `Sections not detected:
['results']`, with `methods` spanning 18,741 chars — it had swallowed Results.
- **Root cause:** the heading extracts as **`"R esults"`**. Elsevier positions
  glyphs individually and this one stranded the capital from the rest of the
  word. The heading vocabulary cannot match it, and unlike the two earlier
  heading defects this is not a vocabulary gap at all — the page prints
  "Results".
- **Fix:** `_repair_split_letters` removes a stranded single letter before a
  heading candidate is tested. The repaired form is used ONLY to test the
  candidate, and is recorded only if it then matches the closed vocabulary, so
  the repair cannot rewrite prose or invent a section.
- **Why the repaired heading is recorded, not the literal:** the earlier rule —
  never rewrite a paper's heading, because `Section.heading` feeds the Location
  column — is about headings the paper really prints. `"R esults"` is OUR
  extraction artifact. Recording it would make the artifact of record report a
  typographical error the journal never made; recording `"Results"` reports what
  the page says.
- **Blast radius checked:** patched vs HEAD across all 12 completed-paper inputs
  (10 JATS/text mains plus Hamad's two publisher PDFs) — identical section maps
  and identical `text_sha256`. Of the 5 queued PDFs only 42061686 changes. 51
  tests (2 new), including one asserting a stranded capital that does NOT
  resolve to the vocabulary ("R andomisation") never becomes a boundary.
- **Related harness change:** `bin/scaffold.py` aborted on ANY parse warning.
  `"No 'Abstract' heading; front matter mapped as abstract"` is informational —
  common in publisher PDFs and the correct reading — so it now prints as a note
  and only genuine warnings block. `Sections not detected` still aborts.
- Status: done, unreleased. Rides with whatever carries the introduction fix.

---

## 2026-08-22 · Journals that print no "Introduction" heading had it swallowed by the abstract
Parsing the British Journal of Anaesthesia PDF for PMID 42509157 produced **no
warnings** but a section map with no `introduction`: the abstract section ran
7,320 chars and ended on "Our objectives were to estimate clinical
noninferiority…" — plainly introduction prose.
- **Root cause:** the word "Introduction" appears nowhere in the PDF. BJA house
  style runs the introduction unheaded after the abstract's front matter. The
  detector opens a section only on a heading, so there was nothing to match.
  This is NOT the closed-list problem fixed earlier the same day — widening the
  heading vocabulary cannot detect a heading that does not exist.
- **Why it mattered more than a mislabel:** `assess.py::_manuscript_block` emits
  `<<SECTION abstract>>` around that text, and TARGET items 1a/1b are *abstract*
  items. A scorer could credit an abstract requirement using introduction prose —
  a wrong verdict, not merely a wrong Location.
- **Fix:** `_split_unheaded_introduction` in `ingest.py`. When an `abstract` is
  present and `introduction` is not, find the last front-matter line in the
  abstract span (Keywords / Received / copyright / licence / masthead / a
  key-points bullet) and cut at the first paragraph start after it — a line
  opening with a capital following a line that closed a sentence. Below 800
  chars of introduction or 200 chars of retained abstract, no split is made.
- **What stays with the abstract, deliberately:** journal front matter and any
  key-points box. Of the canonical sections, `abstract` is the closest fit for
  journal-produced summary content, and the alternative — inventing a heading —
  is what the 2026-08-22 methods-heading entry rules out.
- **The introduction gets `heading == ""`,** because the paper prints none.
  Reporting a heading the document does not have would misstate the Location
  column; an empty heading says "unheaded run", which is the truth. This matches
  the existing front-matter-as-abstract behaviour.
- **No warning is emitted.** In this pipeline a warning means "fix ingestion
  before scoring" and aborts `bin/scaffold.py`; a successful split is not a
  defect. The recovered section is visible in the section map the operator
  already reads.
- **Blast radius checked, not assumed:** patched and unpatched `ingest.py` were
  loaded side by side against all 10 completed papers — **10/10 byte-identical
  section maps and identical `text_sha256`**, including Hamad, the one completed
  paper scored from a publisher PDF. No issued assessment is disturbed. Of the 5
  queued PDFs, 3 recover their introduction (42509157, 42155916, 41713828), 1
  already had a real heading (42061686), and 1 (41834103) finds no confident
  boundary and is left exactly as before — the conservative fallback.
- **Follow-up (same day), drop caps:** the first cut rule landed a paragraph late
  on PMID 42155916 (*Fertil Steril*), leaving the introduction's opening
  paragraph inside the abstract. Cause: Elsevier sets a section's first letter
  large, and it extracts alone on its own line — `"U"` then
  `"terine fibroids (leiomyomas) are common..."`. A lone capital followed by a
  lower-case continuation is now recognised as a paragraph start, which is a
  strong signal precisely because a drop cap opens a section. A test pins the
  converse: a lone capital followed by an UPPER-case line (an author initial,
  `"J" / "DiTosto"`) must not be read as one. This also improved 41713828, whose
  introduction opens `"C" / "alculous biliary diseases..."`.
- Status: done, 53 tests (5 new). **Not yet released** — see the open question in
  the 0.1.3 entry below.

---

## 2026-08-22 · Section detector's methods vocabulary was missing "Participants and Methods"
A real run on a Wiley paper (PMC13369797, *Pharmacoepidemiol Drug Saf*) returned
`Sections not detected: ['methods']`, with `introduction` spanning 17,710 chars —
it had swallowed the entire Methods section.
- **Root cause:** the methods entry in `_HEADING_PATTERNS` (`ingest.py:42`)
  matched only `methods` / `materials and methods` / `patients and methods` /
  `study design and methods`. The paper heads its methods **"Participants and
  Methods"**. The heading vocabulary is a closed list and this variant was absent.
- **Fix:** added `participants and methods`, `subjects and methods`, and
  `methods and materials` to the alternation.
- **Why not normalize the heading upstream in the extractor:** `Section.heading`
  carries the paper's literal heading text and feeds the rendered checklist's
  Location column. Rewriting "Participants and Methods" → "Methods" in an
  extractor would make the artifact of record misreport the paper. The defect was
  in the reader's vocabulary, not in the document.
- **Blast radius checked, not assumed:** patched and unpatched `ingest.py` were
  loaded side by side and used to parse the three papers then in flight. Two
  (PMC12784257, PMC13288736) produced **byte-identical section maps**; the third
  gained `('methods', 'Participants and Methods')` and cleared its warning. All
  three produced **identical `text_sha256`** — section detection does not feed the
  hash, so no already-scored assessment is disturbed and no re-scoring is implied.
  46 tests pass.
- **Consequence for scoring, worth knowing:** `assess.py::_manuscript_block`
  embeds `<<SECTION {name} — {heading}>>` markers in `user_content`, so a
  mis-segmented parse doesn't merely mislabel the Location column — it hands the
  scoring model a mislabeled manuscript. This class of bug is silent and belongs
  in the "fix before scoring, don't score around it" category.
- **Operational note for anyone fixing ingestion:** a long-lived MCP server
  process holds `target_mcp` already imported and will NOT pick up the edit
  without a reconnect. Verify through a fresh process (the batch harness added
  `bin/scaffold.py` for exactly this).
- **Open question — INGEST_VERSION:** left at 0.3.0. The change alters the section
  map but not extracted text or hashes, so it is not an extraction change in the
  sense the stamp was designed to track; bumping it would also make future
  re-renders of already-issued checklists carry a different stamp for identical
  text. Flagging rather than deciding unilaterally.
- Status: **shipped in 0.1.3** (2026-08-22). Committed as `4e10b21`, merged via
  PR #2. INGEST_VERSION deliberately left at 0.3.0 per the open question above.
- **RESOLVED (2026-08-22) — 0.1.3 is abandoned; the release is 0.2.0.** The open
  question below was decided by the user after the facts were checked rather
  than inherited:
  - **0.1.3 was never published.** PyPI carries only 0.1.0, 0.1.1 and 0.1.2, and
    the repo has NO git tags, so nothing immutable referenced the number and it
    was free to reuse. It is being retired anyway, so that "0.1.3" means exactly
    one thing: a release that never shipped.
  - **0.2.0, not 0.1.4**, because `c1665b3` adds `section_hints` — a new public
    parameter on the `parse_manuscript` tool. That is a feature, and burying a
    public API addition in a patch bump misdescribes it. The addition is
    backward-compatible; the bump signals it, it does not warn of a break.
  - **Six commits post-dated the 0.1.3 build**, not the five previously recorded
    here. `4e10b21` (methods-heading variants) was already IN 0.1.3 — merged at
    10:29, version-bumped at 10:31 — and `c2ebf64` (stranded leading capital)
    had been omitted from the list. The unreleased code is `28f24a8`, `c2ebf64`,
    `fde5e3e`, `24b3f07`, `c1665b3`, plus docs-only `fc689d8`.
  - **The stale-artifact warning was correct and is now moot.** The built
    `dist/target_mcp-0.1.3*` wheel was verified to contain NONE of the above:
    zero occurrences of `section_hints`, `_split_unheaded_introduction`,
    `_repair_split_letters` or `_LONG_ABSTRACT`. Those artifacts have been
    removed rather than left next to the new ones, so there is nothing stale to
    upload by accident.
  - **Known-open at release time, deliberately not held for:** the glyph-split
    repair gap (`_space_starved` catches only MISSING spaces, not spaces
    inserted inside words) and CID-0/NUL normalisation. Both are recorded in the
    batch's FINDINGS.md. Shipping the five verified commits was preferred over
    rushing a detector whose naive form false-positives on ordinary English.

---

## 2026-08-18 · Ingestion repairs lost word boundaries; the bundle stamp tells the truth
A real run on a JAMA Network Open paper rendered every evidence quote as
run-together text (`Weconductedacomparativeeffectivenessstudy`). That publisher
positions each glyph instead of emitting space characters, so both pypdf and
pdfplumber-at-default return spaceless text.
- **Why the existing fallback missed it:** `_too_sparse` triggers on *character
  count*, and the text was plentiful — just spaceless. Verdicts were unaffected
  (a model reads it fine); the damage landed entirely on the rendered artifact of
  record, which quotes the ingested text verbatim.
- **Fix:** `_space_starved` (space fraction < 0.08 — English prose runs 0.13–0.18,
  the broken extraction ~0.02–0.03) triggers one repair re-extraction via
  pdfplumber `x_tolerance=1.0, use_text_flow=True`, adopted only if it is not
  sparse *and* improves spacing. Engine stamped `pdfplumber/x_tol=1.0+flow`.
- **Both settings must ship together:** `x_tolerance` alone position-sorts the
  page and interleaved a Key Points sidebar mid-sentence into the abstract;
  `use_text_flow` preserves the PDF's own content-stream order.
- **PyMuPDF rejected:** it solves this cleanly but is AGPL; this package is
  Apache-2.0.
- **A healthy document is never re-extracted,** so a tighter tolerance cannot
  introduce spurious mid-word splits where nothing was wrong. Validated at 99.84%
  word-level agreement against a PyMuPDF ground truth (only diff: a rotated
  Kaplan–Meier axis label).
- **Separate provenance bug fixed in the same pass:** `build_bundle` hardcoded
  `extractor_version=EXTRACTOR_VERSION`, so *every* supplement merge mislabelled
  the engine that actually read the main text. It now carries
  `main.extractor_version`.
- **Consequence:** ingested text changes → `text_sha256` and the provenance stamp
  change. Re-issuing an earlier assessment yields a new stamp with identical
  verdicts; that is correct, not drift.
- Status: **shipped in 0.1.3** (2026-08-22), `INGEST_VERSION` 0.2.0 → 0.3.0, 46
  tests. It sat unreleased in-tree from 2026-08-18 until 0.1.3 carried it out.

## 2026-07-20 · Launched: Apache-2.0, PyPI, DNS-namespaced MCP registry
Went public on GitHub + PyPI (`target-mcp`) + the MCP registry
(`com.blackswancausallabs/target-mcp`).
- **License:** Apache-2.0 (patent grant fits a lab shipping an instrument);
  checklist wording stays CC BY-ND (see NOTICE). PEP 639 SPDX
  `license = "Apache-2.0"` in pyproject so PyPI shows a clean label, not the full
  text (that fix drove the 0.1.0→0.1.1 bump).
- **Registry namespace = DNS, not GitHub.** Chose `com.blackswancausallabs/*`
  (DNS-verified, already used for `dagstudio-mcp`) over `io.github.*`, which 403'd
  because it needs *public* GitHub org membership. DNS auth uses the ECDSA P-384
  key at `~/.config/mcp-publisher/bscl-mcp-dns-key.pem`.
- **Gotchas hit, so a future publish doesn't:** description ≤100 chars; `$schema`
  must be the current `.../2025-12-11/server.schema.json` (date + filename both
  moved); registry JWT expires fast (login right before publish); **PyPI ownership
  proof** = `<!-- mcp-name: … -->` must be in the PyPI package README, and PyPI is
  immutable so that meant a 0.1.2 re-upload before the registry accepted it.
- Status: done. Next = promotional (video + LinkedIn), then gold-standard validation.

## 2026-07-20 · Batch corpus runs are a headless CLI, not an MCP tool
`target-mcp-corpus` (`corpus_run.py`) runs concurrent fetch+judge over a PMCID
list; `run_corpus()` uses a bounded ThreadPoolExecutor (both `retrieve_bundle`
and `run_judge` build their own client per call → thread-safe), isolates
per-paper failures, retries transient errors, and rolls up via `aggregate_corpus`.
- **Why a CLI, not a tool:** a 300-paper run is 1–1.5h; a multi-hour MCP tool
  call would blow the client's request timeout (same failure class as the render
  bundle). Interactive re-roll-up stays available via `aggregate_corpus`.
- **Why now:** judge is ~a few min/paper (one API call, ~7k output tokens) — the
  "20 min/paper" fear was the *interactive scaffold* experience. The real gap was
  that nothing ran concurrently (serial ~10–20h). `fetch_fn`/`judge_fn` are
  injectable — testable without net/API, and the seam for a Message-Batches judge.
- Status: done; 44 tests.

## 2026-07-20 · Parallel fan-out is a client-side skill, not a server feature
The validated parallel scoring (split 39 leaves across subagents, ~2 min vs ~20)
is packaged as a Claude Code skill (`.claude/skills/target-checklist-fanout/`),
not baked into the server.
- **Why:** subagent fan-out is a client capability (Claude Code CLI / Desktop
  Code+Cowork tabs) — it doesn't exist in the Desktop Chat tab or non-Claude MCP
  clients, so it can't be a portable server guarantee. The skill is an accelerator
  with a single-pass fallback; all MCP calls stay with the orchestrator so
  subagents need no server reachability. The portable version is the future
  server-side parallel judge (which can also stamp the model truthfully).
- **Provenance rule baked in:** pin the subagent model + attest the same one to
  `submit`, else scaffold can only honestly say `model unspecified`.
- Status: done (skill + README packaging); 44 tests.

## 2026-07-20 · Full APA reference of the assessed manuscript on every render
Renders identified the paper only by the short `manuscript_id` (e.g. a PMCID),
which is not a citation. New `SectionMap.citation` field flows parse →
assessment → report; all three renderers show "Manuscript assessed: <APA>",
falling back to `manuscript_id` when absent.
- **Sourcing:** agent-supplied on `parse_manuscript` (`citation=`, docstring
  instructs APA from the paper in hand); auto-built from JATS `article-meta` on
  `parse_pmcid` (`citation_from_jats`, best-effort — returns "" rather than
  raising; `citation=` overrides). JATS author markup varies (contrib-type on
  the contrib vs content-type on the group); both handled, verified live on
  PMC8693691 + PMC9989554.
- Status: done; 37 tests.

## 2026-07-20 · Inline report bundle slimmed to HTML-only by default
`submit_scaffold_verdicts` now renders only HTML into `report` unless the caller
passes `report_formats=` (any of `html`/`markdown`/`docx`).
- **Why:** in real Claude Desktop use the triple-format bundle (a) caused a
  4-minute client timeout on the first `submit` call — the same call with
  `render=false` plus a separate render succeeded immediately — and (b) burned
  the agent's context window: the docx base64 blob alone is 10–30k tokens of
  noise the model drags through every later turn, and markdown duplicated the
  HTML's content. Chat-side context is the scarce resource in scaffold mode
  (the manuscript already transits it up to three times).
- **Anti-drift preserved:** exactly one sanctioned, stamped render still falls
  out of validation; markdown/docx are one `render_checklist` /
  `render_checklist_docx` call away from the same stamped artifact.
- Status: done; 35 tests.

## 2026-07-20 · HTML renderer + structural anti-drift safeguards
An agent, reviewing a paper, hand-built its own Word document instead of calling
the sanctioned renderer — a richer analytic memo that nonetheless inherited the
checklist's authority without its provenance. Root cause: rendering was a
separate, optional, forgettable call (and the renderer wasn't even in the agent's
loaded toolset). Fix is STRUCTURAL, not advisory (tool instructions are the
weakest layer — the agent had the right instruction and drifted anyway):
- **The deliverable falls out of validation.** `submit_scaffold_verdicts` now
  returns the finished, rendered artifact inline in `report` — Markdown + HTML +
  .docx bytes — so there is no separate render step to skip. `render=False` opts
  out. This is the highest-leverage change: the right path is the only path.
- **Self-attesting provenance stamp.** `render.provenance()` derives a short
  `stamp` (TGT-XXXXXXXXXXXX) from spec version + ingested-text sha256 + prompt
  hash. Every render carries it: Markdown/HTML footer, HTML `<meta>` tags, and
  .docx **core properties** (keywords=stamp, comments=hashes) + footer. A
  hand-built document cannot carry the correct stamp, so drift is detectable at
  point of use — worth having for a regulatory-grade instrument regardless.
- **Tool language as the belt, not the fix.** submit/instructions now state the
  stamped `report` is the ARTIFACT OF RECORD; the `items` verdicts are an
  intermediate object; do not present a hand-assembled report as instrument
  output. Explicitly PERMITS an analytic memo but requires it be labeled
  commentary that cites the stamp — separating the narrative from the canonical
  form rather than banning it (the memo was real added value; the problem was it
  masqueraded as the assessment).
- **Honest boundary:** a server cannot stop a client agent from calling docx-js.
  These make the sanctioned path cheaper (inline render), make deviation
  detectable (stamp), or are advisory (language). Full removal of discretion is
  only the inline-render piece. A client-side pinned skill/workflow is the
  complementary lever for the user's own runs.
- **`render_checklist_html` tool** (new, 11th): self-contained single-file HTML
  page (`render_html.py`), committed single light-canvas theme (no dark variant,
  so it never flips to black in a dark-mode viewer), styled to the BSCL registry
  identity (canvas #F4F1E8, black divider bar, teal #15655A accent, oxblood
  #9B3A2E). Returns the HTML string + base64. Renders identically on any host
  (Claude, OpenAI, plain file) — only the Artifact hosting layer is Anthropic-only.
- Status: done. 35 tests pass (was 30).

## 2026-07-20 · Report header restructured (user preference)
The completed-checklist header (Markdown + .docx, both views) now reads:
- **Title:** "Transparent Reporting of Observational Studies Emulating a Target
  Trial (TARGET) Checklist" (the published guideline's full name), replacing
  "TARGET reporting checklist — completed assessment".
- **Citation** directly under the title (moved up from the footer; footer keeps
  the CC BY-ND license line only).
- **One instrument line:** "Instrument: TARGET MCP (Black Swan Causal Labs), spec
  <v> · <mode> mode · model <model> · assessed <YYYY-MM-DD> · supplement:
  <status>" — consolidates the old spec/mode/model prov line + separate
  supplement-status line. Date is truncated to the day; supplement underscores
  shown as hyphens; an `external:` model prefix is stripped for display.
- **Removed** the "third-party reading … not an author self-report … verdicts
  assess completeness not quality" note (`INSTRUMENT_NOTE`, and
  `attribution.instrument_note`) — the instrument line already signals it's a
  tool-produced assessment. User found the note unnecessary.
- **Completeness** line capitalized (Reported/Partial/Not reported/N/A/Not
  assessed) and the "(of N leaves)" parenthetical dropped.
- **Subtitle + "third-party" scrub (later same day):** the agent was labeling
  the enriched output "TARGET Checklist — Third-Party Reporting-Completeness
  Assessment" — its own synthesis, not our render (our title spells TARGET out).
  Added `render.SUBTITLE = "Black Swan Causal Labs — Completeness Assessment"`
  under the title in both renderers, and removed the "third-party" framing from
  the tool/docstring language (logo-gating text now says "the enriched view" /
  "machine-generated assessment") so the agent stops producing that phrase.
- Shared helpers `render.TITLE`, `render.SUBTITLE`, `render.instrument_line()`,
  `render.completeness_line()` drive both renderers.
- Status: done. 31 tests pass (assert subtitle present + no "third-party" in output).

## 2026-07-20 · Agent-boundary fixes from a second real-use bug report
A second run (agent-in-a-chat, files on a different filesystem) surfaced I/O-
boundary bugs plus the root cause of the submit serialization crash.
- **docx deliverable now returns its bytes.** `render_checklist_docx` wrote to
  the server's filesystem and returned a server-side `path` the caller couldn't
  read — making the one tool whose job is the submission-ready deliverable
  unusable from a chat/agent context. The return now carries `content_base64`
  (+ `content_type`, `filename`); `path` is documented as server-local only.
- **submit serialization crash — root-caused and fixed.** "None is not of type
  'object'" was NOT the not_reported/empty-evidence path (the reporter's guess).
  `total=False` makes every field emit `default: null` in the generated schema;
  `usage` is a plain `dict` present only in judge mode, so scaffold returns omit
  it and a validator that fills defaults injects `usage: null`, which fails
  `type: object`. Fixed by typing `usage: dict | None` so the null-default is
  valid. (Only manifests under SDKs that fill defaults, which is why it repro'd
  for the reporter but not locally.) The write always succeeded; only the
  response validation failed — the dangerous "success looks like failure" shape.
- **Tool descriptions lead with text/PMCID, not path.** `document` paths must be
  readable on the SERVER host; an agent's uploaded files (mounts, sandboxes) are
  not. parse_manuscript + top-level instructions now lead with "paste the text /
  use a PMCID" and flag that a path is server-local only.
- **protocol_table_detected content fallback.** Was structure-keyed (needed the
  literal word "table"), so raw-text/docx ingestion (which #3 pushes callers
  onto) blinded it even with a canonical spec↔emulation table present. Added
  `_PROTOCOL_TABLE_HEADER_RE`: a column-header signature requiring a pipe/tab
  separator between "target trial"/"component"/"specification" and "emulat", so
  delimited tables register without false-positiving on prose.
- **get_checklist marked optional.** It duplicates the rubric that
  assess_manuscript already embeds; docstring + instructions now say it's
  introspection-only, not a required step (avoids a large duplicate payload).
- Status: done. 31 tests pass (was 28).

## 2026-07-19 · Robustness fixes from a real-use bug report
Fixed a batch of ingestion/serialization bugs surfaced by running the server on
a live paper. Most were silent-failure bugs (the worst kind).
- **Silent path truncation → loud raise.** `parse_document` treated any string
  that wasn't an existing file as raw text, so a mistyped or relative path (the
  server's cwd under Claude Desktop is often `/`) was ingested as its own
  ~30-char "manuscript." Now a string that *looks like* a path (single line, a
  doc extension or a separator) but doesn't resolve raises `FileNotFoundError`
  naming the cwd. Genuine inline text still parses.
- **No-text-layer PDFs → extractor fallback + loud raise.** pypdf returned
  near-nothing on an accepted-manuscript proof that pdfplumber read cleanly.
  Added a pypdf → pdfplumber fallback (`_extract_pdf`) and `_assert_plausible`,
  which raises `ExtractionError` when a paged doc resolves to <100 chars (scanned
  / watermarked, needs OCR) instead of assessing near-empty content. pdfplumber
  is now a dependency; the extractor stamp records which engine ran (bumped to
  `target-mcp-ingest/0.2.0`).
- **Section-order gating relaxed.** `select_leaves` excluded 36/39 leaves
  whenever Methods/Results headings weren't detected — which happens for valid
  layouts (Methods after Discussion in Nature-family proofs). Now a substantial
  body (>= 6000 chars) also unlocks the full checklist; the section map is a hint
  for locating evidence, not a gate on whether content exists. This also removes
  the need to manually reorder text, which was the source of the "spec leaf
  stamped Discussion" wrong-provenance complaint.
- **Unresolved quotes carry a reason.** An evidence quote that doesn't resolve
  now gets an actionable `reason` (paraphrased / not verbatim / possibly in an
  un-ingested supplement) so the in-loop agent can fix the quote instead of
  facing an opaque flag. (Note: `locate()` uses `.find`, which takes the first
  match, so *ambiguity* was never the failure mode — *no verbatim match* was.)
- **docx default path → temp dir.** `render_checklist_docx` defaulted to a bare
  relative filename, which resolved against cwd `/` and failed. Now defaults into
  `tempfile.gettempdir()`.
- **Parse cache survives a restart.** `submit_scaffold_verdicts` now accepts
  `document=` to re-parse transparently when the in-process `text_sha256` cache
  has been wiped by a restart, with a clearer error otherwise — so staged
  verdicts aren't lost.
- **Could not reproduce** the `None is not of type 'object'` submit crash in
  current code — an unresolvable quote now returns cleanly and flags the leaf, so
  it was likely pre-structured-I/O. The unresolved-reason work covers the
  actionable core of that report.
- Status: done. 28 tests pass (was 21).

## 2026-07-19 · Removed the critical floor entirely (reverses all prior floor decisions)
Deleted the critical-floor overlay root and branch: `governance.py`, the
`check_critical_floor` tool, the `critical_floor` block + per-leaf flags in the
spec YAML, the floor distribution in `aggregate_corpus`, the `critical_floor`
markers in `corpus.py`/`validate.py`, the render banner + ⚑ markers, and the
`SUPPLEMENT_CONFIDENT` / indeterminate-gating machinery that existed only to
qualify floor failures. The tool now outputs the 39 verdicts + evidence + a
completeness tally, and makes no pass/fail claim.
- **Why:** the floor was a BSCL invention, not part of published TARGET (which
  deliberately tiers no items). In a tool whose value proposition is faithfully
  completing the TARGET checklist, a non-TARGET pass/fail gate was off-message
  and actively confusing in testing — it read as a *quality/adequacy* judgment
  layered on top of *reporting-completeness* scoring, two different registers.
  It also added no information: it was a derived rule over six verdicts a reader
  can already see in the table. The user hit exactly this confusion on a real
  paper and chose full removal over demote-to-opt-in.
- **What was preserved:** the substantive causal-inference insight (time zero,
  estimand, identifying assumptions are the causal spine) still lives in the
  leaf `assessor_notes`; the "absence ≠ finding" safeguard now rests on
  `supplement_status` being surfaced on every render (a reader can discount a
  not_reported that may reflect an un-ingested appendix) rather than on the
  floor's indeterminate gating.
- **This supersedes** the earlier floor decisions below (strict floor, floor as
  BSCL overlay, indeterminate-gating). They are kept as history; the floor no
  longer exists.
- Status: done. 21 tests pass (was 24; three floor-specific tests removed, their
  non-floor coverage folded into the finalize/aggregate/render tests).

## 2026-07-19 · Structured tool I/O (inputs + output schemas)
Replaced JSON-string tool parameters with structured array/object inputs
(`submit_scaffold_verdicts(items=[...])`, `check_critical_floor(assessment={...})`,
`aggregate_corpus`/`build_coding_sheet(assessments=[...])`,
`validate_against_gold(instrument=[...], human_codings=[...])`) and declared
`outputSchema` on all nine tools via `total=False` TypedDicts.
- **Why:** the JSON-string params were a workaround; the 2026-07-28 MCP spec
  lifts tool in/output to full JSON Schema 2020-12, and the current SDK (1.28.1)
  already supports structured I/O. Cleaner, host-validatable.
- **Gotcha recorded:** the SDK *strictly validates* returns against the schema —
  a missing required field is a hard error. Hence `total=False` (optional keys)
  **and** `X | None` on nullable fields (`n_pages`, `temperature`,
  `pooled_*`, `critical_floor_distribution`). `total=False` alone does not allow
  a present-but-null value.
- Status: done, committed. `assess_manuscript` left as `dict` (polymorphic
  scaffold-vs-judge return).

## 2026-07-19 · Keep judge mode; going open source
Judge mode stays (not deleted) even though it is not used in the interactive
review case.
- **Why:** it will be reused by the separate corpus/batch project, and the
  two-mode architecture is intentional. Project will be published open source.
- **Open-source prep still TODO:** LICENSE (code license distinct from the
  CC BY-ND checklist provenance note), git-history secret scan, CONTRIBUTING.
  `.anthropic-api-key` is git-ignored and was never committed.
- Status: decision recorded; prep not yet done.

## 2026-07-19 · Scaffold is the default assessment mode
`assess_manuscript` defaults to `mode="scaffold"`; the tool is framed around
reviewing one publication.
- **Why:** the everyday case is an agent reviewing a single paper, where the LLM
  is already in the loop — so it should be the scorer. Judge mode (server makes
  its own pinned model call) is redundant there; it earns its keep only in the
  headless/batch corpus case, which lives in a separate project.
- **Judge's actual value** (for the record): pins the whole measurement process
  (model + settings + hashed prompt) server-side, so a corpus result is
  caller-independent, reproducible, and truthfully provenanced — not
  bit-determinism (LLMs aren't bit-deterministic even so).
- Status: done, committed.

## 2026-07-19 · `parse_manuscript` is the primary entry point
Framing across docs/tool descriptions leads with `parse_manuscript` (file-in);
`parse_pmcid` is the corpus/batch or OA-supplement-fetch convenience path.
- **Why:** in practice you are handed a manuscript, not a PMCID. Corollary: when
  given a manuscript, also expect its **supplement** — floor-critical content
  lives there, and `parse_manuscript` takes `supplements=`.
- Status: done, committed.

## 2026-07-08 · Supplement handling + indeterminate-gating
Multi-document ingestion with source-tagged evidence spans; Europe PMC retrieval
(JATS + PMC-hosted supplements); and the rule that a critical-floor failure with
**no supplement ingested** is reported `indeterminate`, not `fail`.
- **Why (empirical):** the Dickerman NEJM exemplar *failed* the floor on its main
  text but its estimand and identifying assumptions were in Table S1 — adding the
  supplement flipped the verdicts. High-impact journals exile methods to
  supplements, so scoring main-text-only systematically under-rates rigorous
  papers. "Absence must never look like a finding."
- `SUPPLEMENT_CONFIDENT = {retrieved, user_provided, none_exists}`; otherwise a
  floor failure is `pending_supplement`.
- Status: done, committed. See `docs/INGESTION-AND-SCORING-DESIGN.md`.

## 2026-07-08 · Materiality layer deferred; floor kept strict
Did **not** loosen completeness verdicts for "obvious" estimands; deferred a
separate materiality/design-risk scorer to a later release.
- **Why:** letting the model decide an estimand is "obvious enough" reintroduces
  the caller-dependent judgment the pinned design exists to remove. Completeness
  (did they report it?) and materiality (how much does the omission matter?) are
  different axes; keep the first pure and reproducible. Floor calibration is a
  BSCL decision, revisitable once gold-standard data exists.
- Status: deferred by user sign-off.

## 2026-07-08 · Pilot corpus run (n=12) as a shakedown, not a claim
Ran the full pipeline over 12 OA studies to prove it end-to-end and measure
coverage — explicitly *not* to estimate literature-wide reporting rates.
- **Finding:** time zero well reported (7d 0.92), estimand/identifying
  assumptions systematically absent (6g 0.00) — the gap TARGET targets.
- **Guardrail:** the numbers are not gold-standard calibrated; the validation
  harness must run before any such number is a claim.
- Status: done. `docs/pilot-2026-07-08.md`; dashboard artifact.

## 2026-07-07 · The critical floor is a BSCL overlay, not TARGET
The six-leaf non-waivable floor (time zero 6d/7d, estimand 6f/7f, identifying
assumptions 6g/7g.i) is a Black Swan Causal Labs governance overlay.
- **Why:** published TARGET presents all 21 items as essential with **no
  tiering**. Stamped `provenance: bscl_overlay` and kept structurally separable
  so a corpus result never misrepresents TARGET as tiering its own items.
- Status: foundational; enforced in the spec and every floor result.

## 2026-07-07 · Foundational build choices
- **Python + FastMCP** (`mcp[cli]`) — best PDF/scientific tooling, natural fit
  for the batch pipeline.
- **39 leaf subitems**, not 21 items — items 1/6/7 have lettered/roman subitems;
  the leaf is the unit of assessment, grouped back by `item_no`. Makes the 6x↔7x
  specification/emulation pairing machine-checkable.
- **Mandatory verbatim evidence resolved to spans** for every reported/partial
  verdict — makes results auditable and gold-standard adjudication tractable.
- **Own-words re-encoding** of item intent, never the copyrighted checklist text
  (CC BY-ND 4.0). Commons hygiene.
- Status: foundational.
