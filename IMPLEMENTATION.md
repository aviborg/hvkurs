# Catalog v2 implementation plan

**Status — opt-in implementation with a local migration wizard.**
[README.md](README.md) describes the read-only audit, separate SQLite review
server, offline comparison, staging, trial and migration commands. The existing importer
and Pages build remain the defaults.

The implementation in [scripts/v2](scripts/v2) reuses the upload, extraction
and decision logic. SQLite keeps immutable versions alongside a relational
publication model. The adapter retains the earlier internal record shapes in
private snapshots so decisions can be replayed. A description from a schedule
can be preserved with `typ = beskrivning` even without a formal syllabus.
Public JSON excludes raw source fields. Legacy exports remain unchanged.

The migration wizard requires explicit decisions on high-priority findings.
It previews the resulting registration counts and records approved corrections
in a separate revision after the historical documents. Replaying a historical
document reapplies those decisions at that boundary. Incompatible values stop
the replay. Legacy exports and the default Pages workflow remain unchanged.

Coverage detection uses headings and timetable patterns and can
miss rows. The audit is advisory. It does not settle findings or apply CSV
proposals. Group comparison uses retrieved candidates and source excerpts.
Live model quality, latency, cost and a genuinely unseen document still need
evaluation before switching. The remaining sections describe the target design.

## 1. Decisions and success criteria

Keep the Swedish review interface, one-document upload, local PDF preview,
editable comparisons and static GitHub Pages site. Keep
`python -m scripts.review_server` as the entry point.

Change the unit of review. Gather the evidence for a course, its variants and
related sessions before proposing changes. A schedule row may describe several
registrations. Several rows may describe a single registration. The reviewer
must see which interpretation the importer proposes and why.

- A missing PDF never removes a syllabus, cancels a session or revokes a link.
- Every proposed change can be traced to source evidence or an explicit human
  correction. A reviewer can challenge an earlier decision.
- Repeating the same import or reopening a review must not duplicate records.
- A clean clone can validate and build the site offline once dependencies are
  installed. The build needs neither private documents nor API credentials.
- Measure missed records, incorrect merges, review effort, runtime and token
  use against the current importer before switching over.

## 2. Current system and target architecture

Today [review_extract.py](scripts/review_extract.py) caches document facts,
[review.py](scripts/review.py) builds proposals and applies decisions, and
[uploads.py](scripts/uploads.py) manages drafts and review history. Course
codes often serve as identity. Matching, grouping and corrections are spread
across several steps. A correction can affect many references, and a later
document can expose an incorrect decision in a finished review.

Keep the working adapters during the transition. Introduce a shared model
between extraction, reconciliation, review and publication.

```mermaid
flowchart TD
    PDF[Local PDF] --> Extract[Extract tables and syllabus sections]
    Extract --> Evidence[(Local evidence and observations)]
    Evidence --> Retrieve[Find related records and source passages]
    Accepted[(Reviewed catalog and decision history)] --> Retrieve
    Retrieve --> Group[Group by course and possible registration]
    Group --> Rules[Resolve unambiguous facts locally]
    Group --> AI[Ask AI about ambiguous relationships]
    Rules --> Check[Validate proposed changes]
    AI --> Check
    Check --> UI[Review evidence and proposed result]
    UI -->|Finish document| Accepted
    Accepted --> Audit[Audit earlier decisions]
    Evidence --> Audit
    Audit --> UI
    Accepted --> Export[Export a reviewed revision]
    Export --> Git[Versioned courses.json and sessions.json]
    Git --> Pages[Static site and GitHub Pages]
```

The two local stores in the diagram are logical sections of one SQLite
database. Only the review service commits accepted changes. Extraction,
retrieval, AI and auditing can propose changes without editing accepted facts.

## 3. Storage, Git and recovery

**Never upload the SQLite database or its backups to GitHub.** Store the
working database locally at `.review/v2/catalog.sqlite3`.
The current [ignore rules](.gitignore) already
cover that path and SQLite journal, WAL and shared-memory files. The separate
directory keeps v2 isolated from the existing review workspace.

| Location | Ownership and retention |
| --- | --- |
| Git | Python, review UI, site, schema definitions, numbered SQL migrations, synthetic tests and the two public JSON exports |
| Local SQLite | Catalog identities, versions, observations, source references, decisions, open issues, proposals and draft edits |
| Private local files | Uploaded PDFs and original review history. Retain separately if source-page inspection or historical replay is required |
| Rebuildable local cache | Parsed layouts, model responses and search indexes. Save evidence used for decisions in the database before discarding caches |
| Private backup storage | Consistent database snapshots, matching manifests and any retained PDFs. Keep a copy outside the checkout and preferably off the workstation |
| GitHub Pages | Only the generated public catalog and static assets |

Use Python's `sqlite3.Connection.backup()` for a consistent snapshot before
migrations and after completed reviews. Record the schema version, catalog
revision, document hashes and snapshot checksum. Keep multiple generations.
A copy of a live main file alone can miss committed WAL contents. See
[SQLite's backup API](https://www.sqlite.org/backup.html) and
[WAL documentation](https://www.sqlite.org/wal.html).

Restore into an empty private directory, check integrity and foreign keys,
then reproduce the expected JSON for the backed-up revision. Test this before
cutover. A Git clone recovers the published catalog. Recovering unpublished
work, review reasoning and source evidence requires the private backup.
Use one authoritative review workspace initially. If concurrent editors
become necessary, put the review service behind a shared application API.
Do not synchronize open database files between machines or branches.

## 4. Data contracts and identity

Define three contracts separately. The extraction model accepts missing,
contradictory and verbatim values. The relational model stores reviewed facts
and their history. The public JSON models explicitly allow only fields needed
by the site. Generate versioned JSON Schemas from the public Pydantic models
and check examples in CI. Keep SQL migrations and schema tests in Git.

Use stable opaque text IDs, allocated once, for courses, variants, sessions
and parts. A corrected name, code, location or date must leave the ID intact.
Preserve existing `session_id` values during migration where unique. Never
derive identity from a mutable title or make a code the primary key.

The tables below are proposed logical schemas. Each row has an ID unless a
composite key is specified. A trailing `?` denotes an optional value. Dates
are ISO calendar dates and day counts are positive. Enable foreign keys on
every SQLite connection and check the catalog revision before each write.

### Courses and syllabi

| Table | Principal fields and constraints |
| --- | --- |
| `course` | `id, name, category, active`. A named course can exist before a syllabus or code is available |
| `variant` | `id, course_id, audience?, designation?`. Create one default variant for a normal course. Distinct registration audiences can have separate variants |
| `course_code` | `id, variant_id, code, normalized_code, role, valid_from?, valid_to?`. Roles are primary, alias or historical. At most one current primary per variant. Ambiguous ownership stays unresolved |
| `course_component` | `combined_course_id, component_course_id, position`. Unique component per combination, no self-links or cycles. Preserve individual courses and any combined syllabus |
| `syllabus` | `id, course_id, variant_id?, revision, approved_on?, school?, owner?, teaching_days?, hours?` plus structured content. Unique revision per scope. Retain previous versions |
| `requirement_group` | `id, syllabus_id, operator, position`. Groups are jointly required. Each group uses AND or OR for its members |
| `requirement` | `id, group_id, target_course_id?, target_variant_id?, text?, position`. Preserve unresolved names and non-course conditions |
| `progression` | `id, syllabus_id, target_course_id?, text?, condition?`. Preserve qualification conditions independently of prerequisites |

Syllabus content includes purpose, learning objectives, selection criteria,
topics, teaching arrangements, examination, literature, role tags and notes.
Preserve list order. Keep explicit hours and teaching days independently.
A variant can use its course's shared syllabus or an approved variant-specific
version. An approved update creates a new revision. Omitted fields retain
their earlier value and evidence unless the reviewer explicitly clears them.

### Sessions and periods

A session represents one registration. Use a single part for an ordinary
dated session. This lets all scheduling calculations use one representation.

| Table | Principal fields and constraints |
| --- | --- |
| `session` | `id, region, organizer?, place?, audience_override?, title_override?, cancelled, deadline?, application_mode?, notes?`. Keep overrides only for meaningful differences specific to this offering |
| `session_variant` | `session_id, variant_id, position, registered_code_id?`. Unique pair. The optional code identifies the accepted registration code for that variant, including an older code when applicable |
| `session_part` | `id, session_id, position, label?, mode, start?, end?, start_basis?, end_basis?, teaching_days?, approximate_period?`. Unique position within a session. Modes include on-site, remote and unspecified |
| `unresolved_reference` | `id, observation_id, owner_id, supplied_name?, supplied_code?, reason`. Retain unresolved links for later matching. Validate owner type and existence |

Keep the exact printed code in evidence even when a reviewer corrects the
registration code. Resolve references by ID. A session covering levels 1 and
2 may link to two variants in one registration. Two audiences with independent
codes on the same dates require separate sessions. A session awaiting a
syllabus can be reviewed without inventing a code or a relationship.

### Evidence and review

| Table | Responsibility |
| --- | --- |
| `document` | Content hash, original filename, publication date if known, applicable year, import order and optional local PDF reference |
| `observation` | Immutable extracted statement, document ID, page, table or section, row or bounding box when available, source excerpt, raw fields and extractor version |
| `proposal` | Proposed operation and affected IDs, exact before and after values, supporting and conflicting observation IDs, rationale and base revision |
| `review_decision` | Proposal, action, field edits, reason, timestamp, prior decision superseded if any, and resulting revision |
| `field_evidence` | Map each accepted field or relationship to its decision and supporting observations. Preserve inherited sources on partial updates |
| `review_issue` | Affected record, field, reason, severity, evidence, status and resolution. A dismissed finding can be reconsidered when the evidence changes |

Store drafts separately from accepted revisions. Save model and prompt
versions with generated proposals. Keep sensitive contact details and internal
comments private. Never interpret a rejected proposal as evidence that the
course does not exist.

## 5. What to derive

| Current field | v2 treatment |
| --- | --- |
| `vecka` | Preserve the printed value in evidence. Calculate display weeks from each part's dates |
| `ar` | Derive the calendar year from start date. Keep a source year or approximate period when exact dates are absent |
| Session `startdatum`, `slutdatum` | Derive each boundary independently from scheduled parts |
| `del_av_kurs` | Use part position, label and mode |
| `canonical_kurskod`, `canonical_kurskoder`, `alternativa_kurskoder` | Resolve from variant, registration and code relationships. Keep a compatibility projection for existing consumers |
| Session `kursbenamning`, `malgrupp` | Use course and variant defaults unless a reviewed session override exists. Preserve unlinked display names |
| `har_kursplan` | Derive from the presence of an accepted syllabus |
| `ansokningsstatus` | Calculate open or expired from deadline and today's date in Sweden. Preserve explicit closure, external registration, ESO and unknown status |
| `needs_human_review`, `review_note` | Derive review state from open issues. Keep remarks with decisions and evidence |
| `raw_*`, `datum_raw`, `ansokan_raw`, `kallor`, `import_keys` | Store in evidence and import tracking. Exclude from public records |
| Teaching days and hours | Retain stated workload. Elapsed calendar time can include breaks, weekends and independent study |

### ISO weeks and incomplete dates

1. Parse Swedish `YWW` as the final digit of the ISO week-year followed by
   two week digits. Use the applicable schedule year and surrounding dates
   to resolve the decade. A publication date alone can be misleading.
2. Validate ISO year and week together using `date.fromisocalendar`. Support
   single weeks and ranges, including year rollover. Flag invalid week 53,
   unclear year or conflicting year digits. Never silently choose a decade.
3. Preserve explicit valid dates. Check each against its corresponding
   printed week. For a missing start use Monday of the first week. For a
   missing end use Sunday of the last week. Fill only missing boundaries
   when the result is consistent with known dates and identifies course time.
4. Save the basis of **each** boundary as printed, inferred from week or
   reviewer-supplied. Mark inferred dates visibly in review and public output.
   Keep the printed week in evidence for rechecking. A week-derived range
   gives a scheduling window, not a count of instructional days.
5. Apply these rules per part. Exclude duration-only independent study from
   overall bounds. An incomplete scheduled meeting keeps its unknown boundary
   open. Never use application weeks to infer course dates.

| Evidence | Expected result |
| --- | --- |
| 2027, `714`, no dates | 2027-04-05 through 2027-04-11, both inferred |
| 2027, `714`, start 2027-04-08 | Keep April 8 and infer April 11 |
| 2026, `603–604`, exact dates missing | 2026-01-12 through 2026-01-25 |
| ISO year 2026, `653–701` | 2026-12-28 through 2027-01-10 |
| `ESO Nov 2027` without a valid week | Preserve month precision, leave exact dates empty |
| Eight days of remote study without dates | Store eight teaching days once, leave both dates empty |

## 6. Example public contracts

Proposed v2 excerpts use Swedish field names. These are illustrative
records with synthetic IDs. During transition keep a separate adapter for the
current JSON arrays and [site builder](scripts/build_site.py). Change the
published format only when its readers and schema tests are ready together.

A shared course with audience-specific registration codes can appear in
`courses.json` as follows.

```json
[
  {
    "id": "c_101",
    "kursbenamning": "GK2 DNBI Krigssjukvård",
    "varianter": [
      {"id": "v_101", "kurskod": "GK2-FÖM 424L0036", "malgrupp": "Sjukvårdare"},
      {"id": "v_102", "kurskod": "GK2-FÖM 524L0037", "malgrupp": "Legitimerad sjuksköterska/läkare"}
    ],
    "kursplan": null
  },
  {
    "id": "c_102",
    "kursbenamning": "GK underrättelsetjänst Hv",
    "varianter": [{"id": "v_103", "kurskod": "HVT422FFU00"}],
    "kursplan": {"omfattning": {"dagar": 15, "timmar": 120}}
  }
]
```

A corresponding excerpt of `sessions.json` shows two independent audience
registrations and one multipart registration. The April 8 resolution here
illustrates a possible confirmed decision.

```json
[
  {
    "id": "s_201",
    "variant_ids": ["v_101"],
    "region": "RHS",
    "ort": "Boden",
    "delar": [{"startdatum": "2027-01-23", "slutdatum": "2027-01-31"}]
  },
  {
    "id": "s_202",
    "variant_ids": ["v_102"],
    "region": "RHS",
    "ort": "Boden",
    "delar": [{"startdatum": "2027-01-23", "slutdatum": "2027-01-31"}]
  },
  {
    "id": "s_203",
    "variant_ids": ["v_103"],
    "region": "HvSS",
    "ort": "Vällinge",
    "sista_ansokningsdag": "2026-11-27",
    "delar": [
      {"benamning": "Del 1", "form": "plats", "dagar": 4, "startdatum": "2027-04-08", "slutdatum": "2027-04-11"},
      {"benamning": "Del 2", "form": "plats", "dagar": 3, "startdatum": "2027-05-21", "slutdatum": "2027-05-23"},
      {"benamning": "Distansstudier", "form": "distans", "dagar": 8}
    ]
  }
]
```

Use a per-boundary annotation such as `"startdatum_kalla": "vecka"` for
inferred dates. Derive audience links from sibling variants. Keep existing
course-code URLs working through the approved code lookup, including aliases.
Do not use a slash, pipe or plus sign in free text as proof of a relationship.

## 7. Extraction, retrieval and reconciliation

### Capture evidence once

1. Hash the uploaded PDF. Reuse an existing review for identical content.
   A changed file is a new document even if the filename is unchanged.
2. Keep page numbers, headings, table headers, row boundaries and continuation
   pages. Extract complete syllabus sections where possible. Retain the
   surrounding heading when splitting long sections.
3. Compare detected syllabus headings and schedule rows with extracted
   observations. Every omission or duplicate needs a reason. Retry only the
   missing region, optionally using the rendered page when layout is unclear.
4. Save observations independently of catalog matching. A new matching rule
   can be evaluated against existing observations without rereading PDFs or
   overwriting prior decisions.

### Retrieve a small body of relevant evidence

Start with exact code and alias lookup, normalized Swedish spelling, title
tokens, abbreviations, SQLite full-text search and fuzzy title ranking. Use
level, audience, region, organizer, location, dates and application details
to separate candidates. Preserve meaningful spaces and Swedish letters in
display codes. Treat code length and GK/FK markers as hints.

Retrieve related rows across the entire incoming document before asking AI.
Then retrieve plausible earlier courses, their syllabus versions, related
sessions, corrections and source excerpts. Include contradictory evidence.
Keep distinct levels and audiences available for comparison. Record which
candidates were retrieved and measure how often the correct one was missing.

This is the retrieval step in retrieval-augmented generation (RAG). Add
embeddings only if evaluation shows that lexical retrieval misses meaningful
matches and embeddings improve recall enough to justify the extra work.

### Bound the AI's role

Use ordinary Python functions first. A future MCP adapter could expose the
same interfaces if other AI clients need them. Keep database writes behind
the review service.

| Operation | Return value |
| --- | --- |
| `search_courses` | Ranked candidate IDs, matching evidence and competing variants |
| `get_syllabus` | Reviewed versions, prerequisites and field sources |
| `find_sessions` | Registrations, parts and candidate duplicate groups across documents |
| `get_source` | A requested page region or excerpt with its observation ID |
| `search_review_history` | Relevant decisions, corrections, reversals and unresolved issues |
| `validate_proposal` | Structural errors, unsupported claims and conflicts without applying changes |

Handle exact matches and calculations locally. For ambiguous cases send one
bounded comparison per related group. Treat source text as untrusted data.
Require structured output with the proposed operation, candidate IDs, changed
fields, supporting observation IDs, conflicting facts and a brief Swedish
explanation. Allow an explicit unresolved outcome. Reject nonexistent IDs,
unsupported dates or course codes and proposals that discard part of a group.
A model timeout leaves a manual review path.

Use the last added document as the default for genuinely new information.
Equivalent wording can retain a reviewed link or clearer phrasing. Missing
text does not erase older content. A contradiction must show both sources.
Never infer an alias solely from a shared course name, or a duplicate solely
from the same date. Use these distinctions throughout the pipeline.

| Relationship | Proposed operation |
| --- | --- |
| Same syllabus, changed code | Preserve identity and propose a new primary code or alias |
| Different levels taught together | Keep both component courses and link the common registration |
| Different audiences registering separately | Link sibling variants and create one session per audience and date |
| Several mandatory meetings with one application | Group the meetings as ordered parts of one session |
| Repeated offering at a different time | Keep separate registrations |
| Conflicting or incomplete evidence | Keep alternatives visible and request a decision |

### Control latency and cost

Cache extraction by document hash, page range, extractor, schema, prompt and
model version. Cache comparisons separately by observations, candidate
revisions, relevant decisions and reconciliation version. Invalidate affected
groups when a reviewer corrects a link. Avoid sending unchanged syllabi and
the entire review history on every request. Set per-document call and token
budgets. Show progress and fall back to manual review when limits are reached.

## 8. Review, correction and audit

Retain the existing Swedish workflow. Review course identity before related
sessions. Refresh undecided suggestions after a correction. Never silently
rewrite accepted, deferred or rejected decisions.

- Show earlier values, latest evidence and the exact proposed result side by
  side. Link each discrepancy to its page or saved excerpt. Mark inferred
  boundaries, uncertain links and differences in audience or course level.
- Before a merge, show every affected session, its dates, registration code,
  source and the resulting parts. Require explicit confirmation for grouping,
  code promotion, contradictory facts and replacement of saved decisions.
  Canceling must leave the draft unchanged.
- Distinguish **Behåll befintlig**, **Avvisa**, **Godkänn** and **Spara till
  senare**. Only unambiguous new proposals qualify for bulk approval.
- At **Slutför dokument**, verify the base revision, validate all links and
  commit the decisions and catalog changes in one transaction. Roll back on
  any failed check. Never hold a write transaction across an AI call.
- **Granska igen** creates a proposed revision. Preview effects on later
  decisions and stop for conflicts. Preserve the earlier version and allow
  reversal through a subsequent decision.

### Audit earlier reviews independently

Historical approval means a reviewer made a decision with the information
available at that time. It does not establish ground truth.

Run a read-only audit over completed records even when no new PDF is
uploaded. Check for omitted source rows, incorrect rejections, ambiguous code
ownership, duplicated sessions, missing periods, contradictory prerequisites,
unresolved links and implausible dates or durations. Surface disagreements
between sources and previous decisions. Distinguish missing evidence from
evidence of an error.

Return findings with affected IDs, sources, current values, proposed changes
and reasons. Rank likely data loss and incorrect merges first. Reviewing a
finding may create a correction proposal. Only an explicit decision changes
the catalog. Exclude superseded corrections from automatic reuse.

## 9. Publication and maintenance

Read one committed catalog revision for both exports. Produce deterministic
UTF-8 JSON with stable ordering. Stage both files, validate their schemas and
references together, build a preview, then replace the pair under the export
lock with rollback on failure. Show the diff and retain the prior pair for
recovery. Refuse to overwrite unexpected manual edits silently.

The target public export uses an allowlist. Exclude PDF names and paths,
raw source cells, contact email fields, prompts, review comments, draft state
and private evidence. Audit the tracked JSON itself for leaks as well as the
Pages artifact. Filtering the site alone leaves committed data visible.

Build the site in [the Pages workflow](.github/workflows/pages.yml) using
only the two published JSON files as catalog data. Preserve course links and filters,
including past and cancelled sessions. Calculate time-sensitive application
status at display time using the Swedish calendar date.

Keep CSV as an optional editing interface. In v2, import edits as proposed
changes keyed by stable IDs and revision. Show a dry run, reject stale edits
and protect derived fields. An omitted row never means deletion. Until that
adapter exists, the current CSV commands still edit only exported data.

## 10. Evaluation before migration

Freeze a baseline from the existing importer. Use synthetic fixtures in Git
and private, read-only replay inputs locally. Run all writes in disposable
workspaces. Replay in document order with only earlier accepted information
available at each step. Hold out at least one catalog from tuning. Never give
the model the decision it is being evaluated against.

Independently verify expected outcomes against the relevant evidence. Mark
disputed cases as unresolved and measure whether the system requests review.
Report agreement with old reviews separately from accuracy on verified cases.

| Regression case | Required result |
| --- | --- |
| Bataljonschefskurs 3 with changing codes | One course identity after confirmation, historical codes preserved |
| IK, GK, FK, FFU N8, GK ÖLAK and broken code lines | Preserve abbreviations and course levels. Normalize only supported code breaks |
| KombU, Ungdomsledarkurs and malformed reading lists | Retain complete section text and list boundaries. Flag missing evidence |
| Instruktörskurs 1 + 2 | Distinguish component codes from aliases. Repeated identical codes require evidence for each level |
| GK2 DNBI Krigssjukvård | Eleven dates yield 22 audience-specific sessions with reciprocal links |
| Multiple rounds of numbered driver training | Keep rounds separate and preserve all gaps between meetings |
| GK underrättelsetjänst Hv | Show April 8 versus 9 for confirmation. Count 4 + 3 on-site days and 8 remote days once. Preserve both sources |
| Missing dates, ESO, ISO year boundary and invalid week | Infer only supported boundaries and retain date precision |
| Missing PDF, repeat upload, rejected proposal and stale review | No implicit deletion, duplication, reversal or overwrite |

Measure extraction coverage, candidate recall, false merges and missed
matches separately. Also record unnecessary warnings, missed contradictions,
manual edits per document, elapsed time, API calls, tokens, cost and cache hits.
Compare cold and warm runs on the same fixtures. Require all safety cases to
pass, no silent destructive changes and no regression in verified matching
quality. Agree on numerical improvement targets after recording the baseline.

## 11. Delivery sequence and rollback

Each phase ends with an independently testable result. Keep the existing
workflow usable until the final switch.

| Phase | Deliverable | Exit check |
| --- | --- | --- |
| 1. Baseline | Isolated replay harness and independently checked examples | Reproducible current results, disputed cases separated |
| 2. Contracts | Pydantic contracts, JSON Schemas, SQLite migrations and ID mapping | Example round trips, constraints and backup restore pass |
| 3. Evidence | Page-aware observations, coverage report and separate caches | Missing rows are visible. Reconciliation reruns without extraction |
| 4. Matching | Local retrieval, grouped comparisons and bounded AI proposals | Compare accuracy, review burden and cost with phase 1 |
| 5. Review and audit | Existing UI backed by proposed changes, reversible decisions and historical audit | Saved draft protections, conflict review and replay tests pass |
| 6. Export | Compatibility adapter, v2 JSON, CSV preview and Pages build | Clean clone builds offline. Links, privacy and deterministic output verified |
| 7. Migration | Explicitly initiated copy into a new workspace, comparison report and controlled cutover | Reviewer approves differences and a restore rehearsal succeeds |

Migration begins with a read-only inventory of the existing working catalog,
history, drafts and exported JSON. Report any divergence. Preserve source
hashes, original IDs, decisions, import order and unresolved references.
Never silently treat exported edits as reviewed facts. If only published JSON
survives, label its origin and missing evidence explicitly.

Run trial conversions on isolated copies. Compare counts, identities,
relationships, course text, registration codes, dates, parts and public output
per record. Require an explanation for every split, merge or omission.
Do not overwrite or automatically migrate a live workspace on server startup.

Before switching, back up the original workspace and finish or explicitly
transfer open drafts. Keep the old implementation and workspace available.
If verification fails, discard the trial copy and continue with the old
workflow. After cutover, preserve any new decisions before switching back.
