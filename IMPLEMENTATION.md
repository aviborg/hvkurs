# How the catalog works

[Start the review server](README.md#import-and-review) to process one PDF.
Each completed review updates a private SQLite catalog. Publishing is a
separate operation that produces three public JSON files. Removing a local PDF
doesn't remove the courses or cancel the sessions it described.

[Import](#from-pdf-to-proposals) · [Retrieval](#retrieval-and-ai-comparison) ·
[Review](#review-a-document) · [Data model](#courses-and-sessions) ·
[Storage](#local-storage) · [Publication](#publication) ·
[Verification](#historical-evaluation)

## From PDF to proposals

```mermaid
flowchart TD
    Upload[Upload one PDF] --> Hash{Already reviewed here?}
    Hash -->|Yes| Saved[Open saved proposals and decisions]
    Hash -->|No| Read[Read PDF locally]
    Saved --> Draft[Review draft]
    SavedPDF[Read stored PDF again] --> Read
    Read --> Forms[PDFium reads recognized syllabus forms]
    Read --> Other[Docling reads other layouts and schedules]
    Forms --> MD[Markdown in page order]
    Other --> MD
    MD --> Plan[Identify courses and schedule rows]
    Plan --> Reuse[Compare source fingerprints]
    Reuse -->|Eligible exact match| Previous[Reuse approved values]
    Reuse -->|New or changed| Extract[Extract structured records with AI]
    Previous --> Check[Validate dates, identities and links]
    Extract --> Check
    Check --> Compare[Retrieve candidates and compare uncertain matches]
    Compare --> Draft
    Draft -->|Finish document| DB[(Local SQLite revision)]
```

### Document identity and page layout

[Upload handling](scripts/review/uploads.py) validates the PDF and hashes
its bytes with SHA-256. A renamed copy has the same identity. An edited PDF
with the same filename has a new identity. Only one draft can be active.
The reviewer controls import order through uploads.

[PDF reading](scripts/importer/pdf_reader.py) combines two local extraction paths.

- [Syllabus forms](scripts/importer/syllabus_pages.py) use the PDF text layer.
  The reader identifies titles from labelled metadata, checks the characters
  recovered from the two metadata columns and keeps the prose in reading order.
  This avoids treating a box around a page of learning objectives as a table.
- Docling uses accurate TableFormer recognition for the remaining page ranges.
  [Schedule processing](scripts/importer/schedule_tables.py) checks column
  positions, page edges and row contents before joining adjacent tables.
  A dated row at the top of a continuation page can then remain a data row.

The Markdown hierarchy reflects the source. A continuation page can add more
sections to the same course. Two labelled courses can also share a page.

```markdown
# Chefsutbildningar

## Gruppchefskurs 1

| Kurskod: | Kursbenämning: |
| --- | --- |
| MAHGK2011230 | Gruppchefskurs 1 |

### Innehåll

### Kursens innehåll och undervisningsformer

## Gruppchefskurs 2
```

For ordinary extraction batches the importer packs complete syllabuses up
to 18,000 characters, repeating chapter or schedule headings when needed.
Longer individual sections can still split. OCR is disabled. A scanned
catalog without a usable text layer may require a searchable source PDF.

### Incremental extraction

[The planner](scripts/importer/incremental.py) fingerprints the recognized
syllabus sections after normalizing whitespace. The complete fingerprint
also includes the chapter. Schedule rows have their own fingerprints based
on the row, column headings and surrounding context. This allows a new
session to be reviewed even when the syllabus is unchanged.

```mermaid
flowchart TD
    Unit[Recognized syllabus] --> Eligible{Unique code and current approved record?}
    Eligible -->|No| Full[Read the complete syllabus]
    Eligible -->|Yes| Same{Same chapter and section fingerprints?}
    Same -->|Yes| Proof{Fingerprint saved with the review?}
    Proof -->|Yes| Check{Unique match with no conflicts or flags?}
    Proof -->|Reconstructed| Confirm[Require human confirmation]
    Check -->|Yes| Keep[Preselect the existing record in the draft]
    Check -->|No| Confirm
    Same -->|No| Safe{Only independent sections changed?}
    Safe -->|No| Full
    Safe -->|Yes| Patch[Send metadata and changed sections]
    Patch -->|Missing or ambiguous reply| Full
    Patch -->|Usable reply| Review[Review proposed values]
    Full --> Review
    Confirm --> Review
    Keep --> Review
```

For example, a change to **Genomförande skola** can be extracted from the
course metadata and that section alone. The importer carries the other
approved values forward. A changed chapter, ambiguous identity or new
section structure triggers a full read. **Läs in på nytt** explicitly bypasses
this reuse path for the selected document.

Schedule reuse requires an unambiguous approved row with a single code,
course name, region and explicit dates in the cells. Audience-specific
registrations and multipart rows need separate interpretation. An overlap
with one period of an existing registration can still help find it.

The review page shows **Återanvänd** and **Ändrade avsnitt**. A preselected
decision remains editable until the document is finished. Previously reviewed
PDFs without recorded fingerprints can provide reconstructed source text.
An identical reconstructed source still needs confirmation because the old
extraction or review may have missed something.

## Retrieval and AI comparison

The importer uses retrieval-augmented generation (RAG) at two points.
During extraction it can supply a few previous examples. After extraction
it compares proposals with selected records from the earlier catalog.
The two tasks have different inputs and outputs.

```mermaid
flowchart LR
    History[(Prior reviews)] --> Examples[Source excerpts and corrections]
    Catalog[(Earlier catalog)] --> Lookup[Codes, aliases and title search]
    Catalog --> Periods[Dates, regions and session parts]
    Examples --> Vectors[Local multilingual embeddings]
    Vectors --> Hints[Rank similar examples]
    Hints --> Extract[Interpret new source text]
    Extract --> Proposal[Course or session proposal]
    Proposal --> Matches[Shortlist candidates]
    Lookup --> Matches
    Periods --> Matches
    Hints --> Matches
    Matches --> AI[Compare related proposals when needed]
    AI --> Guard[Check allowed IDs and evidence]
    Guard --> UI[Show suggested match and conflicts]
```

1. [Extraction](scripts/importer/extract.py) requests structured
   [course and session records](scripts/catalog/models.py). It checks
   labelled PDF headers independently and can retry a missing syllabus.
2. [Evidence handling](scripts/importer/evidence.py) records the source
   excerpt, page when located, extraction version and inferred dates.
   It flags missing syllabuses, unmatched observations and suspicious row counts.
3. [Candidate selection](scripts/retrieval/candidates.py) combines exact codes
   and aliases, normalized names, SQLite FTS5 when available and fuzzy matching.
   It shortlists up to five course codes. Numeric levels help distinguish
   otherwise similar names.
4. [Semantic search](scripts/retrieval/search.py) ranks previous examples
   by meaning and title. It can show up to three examples including rejected
   proposals. A rejection provides context about a decision. It does not
   prove a course is absent. Level and identity checks limit which examples
   can become candidate matches.
5. [Reconciliation](scripts/importer/reconcile.py) groups related proposals
   for comparison in batches of up to eight. Python checks the returned IDs,
   proposed links and evidence against the supplied choices. An unsupported
   result leaves a manual review. Open **Liknande tidigare poster** to see
   the examples and **AI-bedömning** to request a comparison.

For example, a May meeting for Utvecklande ledarskap may be the second
part of a February–May registration. The period matcher checks individual
meeting dates, code, region and available location and audience information.
It can offer the complete registration even when the overall start dates
differ. The reviewer decides whether the meetings belong together.

### Model configuration and privacy

PDF parsing and embedding run locally. OpenAI requests can contain the
filename, extracted text, schedule rows, source excerpts, selected previous
records and corrections. The PDF file stays local. Keep private records,
caches and API credentials out of Git.

| Setting | Effect |
| --- | --- |
| `OPENAI_API_KEY` | Required for live AI extraction and comparison |
| `OPENAI_EXTRACT_MODEL` | Overrides the default `gpt-6-luna` |
| `HVKURS_EMBED_MODEL` | Defaults to `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. Set `off` to disable embeddings |
| `HVKURS_MAX_CALLS` | Defaults to 60 calls during automatic preparation of one document |
| `HVKURS_MAX_TOKENS` | Defaults to 180000 input and output tokens combined |

The first semantic search may download model weights from Hugging Face.
The importer caches vectors by model and text fingerprint. If the model
is unavailable, lexical and structured matching remain available.

The budget is checked before each uncached request, so the last response
can take the total over the limit. A failed comparison permits manual review.
If extraction stops, retrying the same draft can reuse completed batches.
The review page reports actual call and token counts. Its savings estimate
divides skipped source characters by 3.5 and excludes prompt overhead,
responses, comparisons and retries.

## Review a document

1. **Upload in the order you want changes applied.** The most recently added
   document takes precedence when comparing values, regardless of filename
   or publication year. Follow progress on the page. Refreshing reconnects
   to a running import. Use the PDF pane to check the source page, zoom or
   choose **Hämta PDF**.
2. **Review courses first.** The importer compares descriptions with the
   schedule in the same PDF, then checks earlier reviews. Course decisions
   refresh suggested links on undecided sessions. Saved and deferred session
   edits are preserved.
3. **Choose the values to save.** Red shows earlier text and green shows new
   text. The editable value under **Sparas vid godkännande** is the result.
   Use **Använd tidigare**, **Använd senaste**, **Använd förslag** or type
   a correction. Missing fields retain earlier values. Choose **Ta bort
   befintligt värde** to clear one explicitly. Lists such as prerequisites
   and reading material are replaced as a whole.
4. **Save a decision.** **Godkänn** accepts the displayed result.
   **Behåll befintlig** keeps the selected syllabus unchanged, including its
   aliases, and remembers the match. **Avvisa** skips the proposal.
   **Spara till senare** saves an unfinished decision. Resolve all deferred
   items before choosing **Slutför dokument**.

Use the filter to focus on **Nya kursplaner**, **Oförändrade kursplaner**,
**Kompletteringar**, **Motstridiga kursplaner** or **Möjliga kursdubbletter**.
**Nya kurstillfällen** includes new dates for existing courses.
**Motsägelser att granska** shows conflicts that need an explicit confirmation.
Use **AI-bedömning** to retry a comparison or compare another selected record.
For sessions, filter the existing catalog by course name above the comparison
list. Searching keeps the current selection. A valid **AI-förslag** is selected
by default unless you already saved a choice. Check the date, location and
audience before approving, or choose **Lägg till som nytt kurstillfälle**.

**Osäkra fält** shows flagged proposals. Select a field name to toggle its
marker. Approving with no markers clears an unchanged extraction comment.
An edited comment or remaining marker keeps the record flagged. **Nya utan
markeringar** shows candidates for bulk approval. Bulk approval only applies
to eligible items in the current search and filter.

### Codes, aliases and prerequisites

[Course group rules](scripts/catalog/rules.py) give codes beginning with
`FMUS` the group **Musikutbildningar**. Otherwise, names beginning with
`IK` use **Instruktörsutbildningar**. These rules take precedence over the
chapter heading. For schedule-only courses, the heading above the table
on the same page can supply the group. Conflicting or missing headings
fall back to **Övrigt**.

- **Kod i källan** preserves the printed session code. Edit **Kopplade
  kurskoder** to change the link. An approved alias identifies the same
  syllabus. Check the proposed mapping for each level before saving aliases.
  When correcting a syllabus code, select **Använd den angivna kurskoden som
  huvudkod** to make the earlier code an alias.
- For a **combined course**, enter `MAHGK2011230 | MAHFK2011181` in
  **Kurskod** or choose **Kombinera källkoder**. Leave **Alternativa koder**
  empty on a combined syllabus. It remains separate from the individual
  syllabi. Sessions store the component codes as an array. The website matches
  a combined syllabus by its full set of codes, in either order.
- When each code in the same schedule cell identifies a different **target
  audience**, review one session per audience and date. For example, GK2 DNBI
  Krigssjukvård has separate codes for **Sjukvårdare** and **Legitimerad
  sjuksköterska/läkare**. Each proposal keeps the original cell, a single
  course link and its own **Målgrupp**. Select **Annan målgrupp** to check
  the other proposal. The public catalog links the two courses when both
  are available. Keep these codes separate when approving the sessions.
- An accepted session with a clear name and a single new, recognizable code
  can create a course with `har_kursplan: false`. Unresolved codes stay in
  `olosta_kurskoder` and are checked again when later documents are completed.
- Search prerequisites and follow-on courses by name or code. Type a name
  for an unlisted course. Use **Ny kravgrupp** and **Kurs i gruppen** to
  express AND/OR requirements. The importer can reuse unambiguous reviewed
  links and groupings for equivalent wording. Check changes in conditions or
  levels. A recognized chapter supplies **Kursgrupp**.

### Sessions with several parts

One registration with several mandatory periods is one session. Check each
period in **Kursdelar**, including its name, week and dates. Use **+ Lägg till
kursdel** or **Ta bort kursdel** to change the number of parts. The JSON
`delar` array keeps the separate periods. The overall dates use the earliest
start and latest end when all scheduled parts provide the respective date.
Shared remote study is counted once. A **Distansstudier** part with an
explicit number of days and no scheduled dates contributes to course duration
without changing the dates of the meetings.

For a draft with separate rows for the same meetings and remote study, filter
by **Kursdelar att slå ihop** and choose **Granska som ett kurstillfälle**.
Check the proposed dates and **Dagar** for each part. **Avbryt** keeps the
separate decisions. Confirm the dates and choose **Godkänn sammanslagning**
to replace those decisions in the draft. When a complete set of earlier
sessions matches, **Slutför dokument** consolidates them under the first
session ID and retains their source references.

An explicit ESO course date with a usable week can be filled from Monday to
Sunday. An ESO application deadline is separate. Check warnings about dates,
weeks, application deadlines and duration. When a likely year correction is
offered, verify it against the PDF before choosing **Använd**. Changing the
start date also updates the session year.

### Revisiting a decision

Under **Granskade dokument**, choose how to revisit a completed review.

- **Granska igen** restores the saved proposals and decisions. Uploading the
  identical PDF does the same. Use **Avvisade** or **Behållna befintliga**
  to find earlier decisions.
- **Läs in på nytt** runs the current importer on the locally stored PDF.
  This creates fresh Markdown and makes new AI extraction calls. Review the
  new proposals against the previous decisions for that PDF. Select **Använd
  granskat värde** to copy an earlier correction into the editor. Check the
  list of previous entries without a clear match before finishing.

Both options use the catalog as it stood before that document. **Stäng utkast**
discards the draft. **Slutför dokument** previews the catalog changes, including
removals, after replaying later decisions and direct corrections in order.
Only **Bekräfta och slutför** saves the revised review. A conflict leaves the
completed catalog unchanged. A PDF with changed contents starts a separate review.

The [workspace](scripts/review/workspace.py) stores a draft separately from
the completed catalog. [Applying decisions](scripts/review/actions.py)
checks references and session links. A revised document uses its original
position in the history. [The upload workflow](scripts/review/uploads.py)
replays later decisions and direct edits in order before saving a revision.

### Report or correct an error in the local preview

Select **Markera fel** on a course, its detail page or a session. Choose the
field, describe the problem and select **Spara markering**. Use
**Felmarkeringar** in the review header or preview to see all notes, including
those outside the current filters. You can edit an open note, mark it as
resolved or reopen it. Resolving a note only changes its status. It does not
edit the catalog or your import decisions.

Notes stay in SQLite. Public JSON and GitHub Pages omit notes and editing
controls. Finish the open document review before editing the completed
catalog. No PDF upload or AI call is needed for a direct correction.

1. Open **Felmarkeringar** and select **Rätta uppgift** on a report. You can
   also choose **Redigera uppgift** on a course or session without a report.
2. Check the field and value. If a **Kursgrupp** comment matches a group
   name, the form suggests it. Choose **Förhandsgranska** to see the old and
   proposed values, affected codes and number of reports that will close.
3. Choose **Ändra** to revise the proposal or **Bekräfta och spara** to save
   a new local SQLite revision. A shared course keeps its separate registration
   codes. Matching group reports for those codes close together. Reopening
   a report only changes its status. Use the editor again to change a value.

You can edit course text, groups, duration, dates, session details and
existing parts. Use **Granska igen** for code, link and structural changes.
The importer compares new information with earlier corrections and flags
conflicting groups. Export separately when ready to refresh the staged files.

Course codes beginning with **FMUS** use **Musikutbildningar**. Other course
names beginning with **IK** use **Instruktörsutbildningar**. These rules take
precedence over the chapter and also apply to schedule-only courses and older
records in the preview and site build. For a new course found only in a
schedule, the importer uses the heading above its table on the same page
when the accepted rows agree. Missing or conflicting headings give **Övrigt**.

## Courses and sessions

A course describes what someone studies. A variant identifies a way to
register for that course. A session is one registration opportunity, which
can involve multiple variants and several scheduled periods.

```mermaid
erDiagram
    COURSE ||--|{ VARIANT : offers
    COURSE ||--o| SYLLABUS : describes
    VARIANT ||--o{ COURSE_CODE : uses
    COURSE ||--o{ COURSE_COMPONENT : combines
    COURSE ||--o{ COURSE_COMPONENT : contributes
    SESSION ||--o{ SESSION_VARIANT : links
    VARIANT ||--o{ SESSION_VARIANT : identifies
    SESSION ||--|{ SESSION_PART : contains
```

The diagram shows relationships within one revision. The
[SQL migration](scripts/catalog/migrations/001_catalog.sql) defines the
tables, keys and views. The [public models](scripts/publication/contracts.py)
define the JSON fields allowed in [courses.json](data/courses.json),
[relationships.json](data/relationships.json) and
[sessions.json](data/sessions.json).

| Question | How the catalog represents it |
| --- | --- |
| Did the code change? | The same variant can own a primary code and aliases. A session can retain its registration code in `registreringskoder`. |
| Are the audiences different? | A shared course can offer multiple variants. Each independently bookable audience gets a separate session. |
| Are two levels taught together? | `komponenter` links the combined syllabus to the separate courses. A session can link to several variants. |
| Does the course lack a syllabus? | The optional `kursplan` can be absent. Its `typ` distinguishes a full syllabus from a description. |
| Does a prerequisite lack a known code? | Review records can retain names. Published prerequisites point to catalog variants. |
| Is the schedule incomplete? | A part can have exact dates, an approximate period or only a stated duration. An unlinked session needs a display name. |

The working models preserve source fields and uncertainty. The public
[projection](scripts/publication/projection.py) uses durable IDs and the
private identity map. The website derives display names, course codes,
weeks and date ranges. It determines application status from the deadline
and current date. Private source cells, contact details, filenames and
review notes stay out of the public arrays.

### Course relationships

Each row in [relationships.json](data/relationships.json) identifies the target
by `course_id`. Each group under `forkunskaper` must be satisfied. Within a group,
`AND` requires all variants and `OR` accepts any one. An optional `villkor` on
a link qualifies the progression shown on the prerequisite course. For example,
the following course requires either variant.

```json
[
  {
    "course_id": "c_003",
    "forkunskaper": [
      {"typ": "OR", "alternativ": [{"variant_id": "v_001"}, {"variant_id": "v_002"}]}
    ]
  }
]
```

The target's prerequisites determine the links. A source's
`ger_behorighet_till` can supply a condition on an existing link. The site
derives follow-on courses from these groups and credits combined courses
for their `komponenter` while keeping their own registration codes.
A follow-on course can have additional requirements. Text in
`forkunskaper.ovriga_krav` stays in the syllabus. Review mixed groups
containing both catalog and unlinked OR alternatives before export.

Older exports with embedded links are readable. Publish all three files
together. The reader rejects missing targets, duplicate links, self-links
and prerequisite cycles.

### Dates and weeks

The [calendar rules](scripts/catalog/dates.py) interpret `YWW` using the
schedule year and ISO week calendar. In `714`, the `7` identifies the last
digit of the week-year and `14` the week. A week range can cross New Year.

The importer checks explicit dates against the printed course week. If a
boundary is missing and the remaining information is consistent, it can
propose Monday for the start or Sunday for the end. Application weeks are
separate. A conflict or invalid week is flagged for review. Each boundary
can carry its own source, `tryckt`, `vecka` or `granskad`.

| Evidence | Expected result |
| --- | --- |
| 2027, `714`, no dates | 2027-04-05 through 2027-04-11, both inferred |
| 2027, `714`, start 2027-04-08 | Keep April 8 and infer April 11 |
| 2026, `603–604`, exact dates missing | 2026-01-12 through 2026-01-25 |
| ISO year 2026, `653–701` | 2026-12-28 through 2027-01-10 |
| `ESO Nov 2027` without a valid week | Preserve month precision, leave exact dates empty |
| Eight days of remote study without dates | Store eight teaching days once, leave both dates empty |

### Example public records

The following examples use synthetic IDs. The [public schemas](schemas/v2)
define the export format. The [site builder](scripts/build_site.py) and the review
server require the current public format with durable IDs.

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
    "delar": [{"startdatum": {"datum": "2027-01-23"}, "slutdatum": {"datum": "2027-01-31"}}]
  },
  {
    "id": "s_202",
    "variant_ids": ["v_102"],
    "region": "RHS",
    "ort": "Boden",
    "delar": [{"startdatum": {"datum": "2027-01-23"}, "slutdatum": {"datum": "2027-01-31"}}]
  },
  {
    "id": "s_203",
    "variant_ids": ["v_103"],
    "region": "HvSS",
    "ort": "Vällinge",
    "sista_ansokningsdag": "2026-11-27",
    "delar": [
      {"benamning": "Del 1", "form": "plats", "dagar": 4, "startdatum": {"datum": "2027-04-08"}, "slutdatum": {"datum": "2027-04-11"}},
      {"benamning": "Del 2", "form": "plats", "dagar": 3, "startdatum": {"datum": "2027-05-21"}, "slutdatum": {"datum": "2027-05-23"}},
      {"benamning": "Distansstudier", "form": "distans", "dagar": 8}
    ]
  }
]
```

Each part's `startdatum` and `slutdatum` use the same `PartDate` object.
Supply `datum` in YYYY-MM-DD format and omit `kalla` when the source is unknown.
For example, `"startdatum": {"datum": "2027-04-05", "kalla": "vecka"}` is
inferred from a week. Other sources are `tryckt` and `granskad`. Omit unknown
dates. Older flat dates are accepted on read. New exports omit the separate
`startdatum_kalla` and `slutdatum_kalla` fields.

Derive audience links from sibling variants. Keep existing
course-code URLs working through the approved code lookup, including aliases.
Do not use a slash, pipe or plus sign in free text as proof of a relationship.

## Local storage

| Location | Contents | How to update it |
| --- | --- | --- |
| `.review/v2/catalog.sqlite3` | Private catalog, drafts, evidence and decisions | Finish a document or save a correction |
| `.review/v2/pdf/` | Uploaded PDFs | Upload through the review page |
| `.review/v2/extraction/` | Private Markdown, extraction results and AI batches | Created during import |
| `.review/v2/embeddings.sqlite3` | Rebuildable vectors for semantic matching | Populated during search |
| `.review/v2/backups/` | Database copies with matching JSON manifests | Created after a completed revision |
| `reports/v2/` | Staged files and private reports | Run `python -m scripts.catalog export` |
| [data/courses.json](data/courses.json), [data/sessions.json](data/sessions.json), [data/relationships.json](data/relationships.json) | Published courses, variants, prerequisites and sessions | Run `python -m scripts.catalog publish` after checking the preview |
| `_site/` | Generated website | Run `python -m scripts.build_site` |

Under `.review/v2/extraction/<version>/.cache/`, `catalog/<pdf-hash>.md`
contains the full Markdown. The `syllabuses/<pdf-hash>/` directory contains
numbered Markdown files for individual recognized forms. These files help
diagnose extraction problems. Use the review UI for corrections.

[SQLite storage](scripts/catalog/store.py) keeps the active draft and saved
review packages in `workspace`. Each completed `revision` has a snapshot
and a public representation. The document, observation, proposal,
review decision and field evidence tables connect results to their sources.
Audit findings are stored in `review_issue`. The transaction checks the
current revision before committing. A failed backup produces a warning
after the revision has been saved.

### Backups and recovery

**Back up the entire ignored `.review/` folder** outside the checkout.
The database copy alone omits the PDF files. To check a backup, keep its
matching JSON manifest beside it and run `python -m scripts.catalog verify-backup`
with the path to the backup SQLite file.

```powershell
python -m scripts.catalog verify-backup ".review/v2/backups/<backup-id>.sqlite3"
```

Replace `<backup-id>` with the actual filename stem. The command checks
the manifest, checksum, schema, revision, document list and database
integrity in a temporary directory. Keep both files together. A clone
recovers the published records only. Use a private backup to recover
unpublished work and original evidence.

### Continue on another computer

**A new checkout starts from all three files in `data/`.** The review server
validates `courses.json`, `relationships.json` and `sessions.json` together, then loads them into
local SQLite. They supply the earlier courses, aliases, prerequisites,
variants and sessions for matching and AI comparison. A new clone has no
local PDF history, so **Granskade dokument** is empty until you complete a
local review. Check **Granskad katalog** to see the imported records.

1. On the first computer, finish the review, [export, preview and publish](README.md#audit-and-publish).
   Commit and push the code and **all three** files in `data/` together. Staging
   under `reports/v2/` alone does not update the files in Git.
2. Clone or pull that commit on the next computer, install the dependencies
   and configure the API key locally. Run `python -m scripts.review_server`.
   Check the preview and upload the next PDF. Earlier PDFs are unnecessary.
3. Before continuing on the first computer, pull the updated catalog and start
   the server normally. Each checkout keeps its own SQLite database.

The server compares changes on disk with your local work and the last shared
version. Independent changes merge on startup. If both sides changed the same
field differently, **Synkronisera katalogen** shows the previous value and
both alternatives. Select a value for each conflict and choose **Spara lokalt
och fortsätt**. Removing a published record also requires review. If a
document is open, finish or close the draft first. A refresh shows pending
changes if the files changed while the server was running.

Export and publication stop if the on-disk files changed since synchronization.
The server reads the local checkout. It never fetches new commits from GitHub.
Resolve Git conflicts and keep the three JSON files consistent before restarting.
Only published facts travel between machines. Source excerpts, PDFs, drafts,
review history and private error reports stay local.

## Publication

```mermaid
flowchart TD
    DB[(Completed SQLite revision)] --> Export[Export three public arrays]
    Export --> Staged[reports/v2]
    Staged --> Preview[Build a private preview]
    Preview --> Decision{Ready to publish?}
    Decision -->|Revise| Review[Correct the local catalog]
    Review --> DB
    Decision -->|Yes| Guard[Check revision and file hashes]
    Guard --> Files[Courses, relationships and sessions in data/]
    Files --> Git[Commit all three files and push to main]
    Git --> Actions[Validate and build in GitHub Actions]
    Actions --> Pages[GitHub Pages]
    Files --> Clone[Baseline for another checkout]
```

Follow the [publication commands](README.md#audit-and-publish). The
[exporter](scripts/publication/exchange.py) reads a completed revision,
checks all three schemas and cross-references, and verifies that the files can
reconstruct a catalog on another machine. It writes a manifest and reports
differences from the previous staging run.

| Command | What it changes |
| --- | --- |
| `python -m scripts.validate --reviewed` | Checks the completed revision. |
| `python -m scripts.catalog audit --serve` | Serves a read-only report at [port 8766](http://127.0.0.1:8766/). |
| `python -m scripts.catalog export` | Stages files and a manifest in `reports/v2/`. |
| `python -m scripts.catalog publish` | Checks the revision and hashes, saves the previous catalog under `reports/v2/before-publish/` and replaces the local files in `data/`. |
| `python -m scripts.validate` | Reads and validates the published catalog. |
| `python -m scripts.build_site` | Builds `_site/` from `data/` by default. Use `--data-dir` and `--output` to preview a staged export. |

A newer review requires another export. If the published files have changed,
synchronize first. Resolve unexpected edits in the staged files before
exporting again. Publication leaves Git operations to the maintainer.
The [Pages workflow](.github/workflows/pages.yml) builds from the three
committed arrays. It requires no private review workspace.

### Optional CSV review

```powershell
python -m scripts.catalog csv-export reports/v2/check.csv
python -m scripts.catalog csv-preview reports/v2/check.csv
```

Use a new CSV filename for each export. The semicolon-delimited CSV allows
changes to `ort`, `ansvarig_enhet`, `sista_ansokningsdag` and `installd`.
The preview checks the revision and reports proposed changes without
writing them. Apply confirmed edits through **Redigera uppgift** in the local
preview. Omitting rows does not remove sessions.

### Expired sessions

The [daily cleanup workflow](.github/workflows/prune-sessions.yml) runs
[scripts.prune_sessions](scripts/prune_sessions.py) and proposes changes
through a pull request. It drops a session only when every part has a
valid end date and the latest one is in the past. It leaves the course
catalog intact. Running the script locally can edit `data/sessions.json`.

### Website error reports

Reports from the public website become GitHub issues labelled `webbrapport`.
In Claude Code, type `/check-reports`, or `/check-reports 12` for one issue.
It compares each report with the published catalog, the local review evidence
and the PDFs, then proposes a correction and a reply. Nothing is changed or
posted without your approval. Make data corrections yourself with **Redigera
uppgift**, then export and publish.

Run it on the computer that has `.review/` and `input/`. The underlying
read-only command also works alone.

```powershell
python -m scripts.check_reports
python -m scripts.check_reports --find "FMUS425A75X"
```

## Historical evaluation

```powershell
python -m scripts.retrieval.evaluate
```

Run this from a checkout with completed local reviews.
[Evaluation](scripts/retrieval/evaluate.py) reads saved proposals and
each document's earlier baseline. For document three, it uses examples
from documents one and two. It withholds document three's match list and
decisions until scoring. It reads available PDFs to estimate reuse and
builds a temporary vector cache. It makes no OpenAI calls.

| Output | How to interpret it |
| --- | --- |
| `courses_links`, `sessions_links` | Reviewed links to existing records used as the comparison set |
| `*_saved_hits` | Earlier candidate lists that included the chosen record |
| `*_retrieved_hits` | Recomputed lists that include the chosen record |
| `*_first_choice` | Cases where the chosen record ranks first |
| `*_extra_candidates_on_new` | Previously accepted new entries with no original suggestions that now have candidates |
| `unchanged`, `partial` | Recognized forms eligible for complete or partial reuse during replay |
| `different_approved_values` | Reuse candidates where the accepted row differs from the earlier catalog |
| `potential_saved_chars` | Estimated source characters skipped for recognized forms |

Agreement with past decisions measures retrieval. A previous review can be
wrong. This replay cannot establish fresh AI extraction accuracy, the
number of silent omissions or actual API savings. Compare questionable
cases against the PDF.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Uploading the same PDF shows old proposals | The file hash matches a completed review. Choose **Läs in på nytt** for fresh extraction. |
| A syllabus ends mid-sentence | Compare the PDF pane, the full Markdown and the individual syllabus file. If the words appear only in the PDF, investigate layout extraction. If both files contain them, check the structured proposal and the chosen review values. |
| A new session appears as a duplicate | Compare the audience, registration code and each period. A shared course name or one matching weekend is insufficient to identify a registration. |
| Semantic search is unavailable | Check that the virtual environment has the requirements installed and can download the model on first use. Check whether `HVKURS_EMBED_MODEL=off` is set. |
| The public preview looks stale | Check which directory the web server serves. `_site/` uses the last site build. `reports/v2/site/` uses the last staged preview. Rebuild the relevant directory and reload the browser. |
| The browser blocks a script opened via `file://` | Use the [local HTTP preview](README.md#preview-the-published-site). |
| Export or publication stops after a Git pull | Finish or close the draft, restart the review server, resolve synchronization conflicts, then export and preview again. |

## Start a separate verification run

For a clean verification run **only**, use this command on the first start.

```powershell
python -m scripts.review_server --empty
```

This skips the published baseline and refuses to reset an existing workspace.
Use a separate checkout to keep your current workspace intact. Resume
the verification run with the normal command, without `--empty`.

Upload one PDF at a time. Review each document before continuing.
Compare against the previous run after review
so previous decisions do not influence the new extraction. Keep the
published files unchanged until you have verified the new catalog.
If the run intentionally replaces an existing catalog, its first publication
requires `python -m scripts.catalog publish --replace` after export and preview.
This replaces the entire previous catalog, even if you reviewed only a few PDFs.
It cannot bypass a change to the files since synchronization. Use ordinary
`publish` on subsequent runs and on the second computer.

## Regression tests

Run the automated tests from the repository root.

```powershell
python -m unittest discover -s tests -v
node --test worker/index.test.mjs
```

The second command needs Node.js and tests the
[error report service](worker/README.md) behind **Markera fel** and
**Rapportera fel** on the public website.

## Package map

| Package | Responsibility |
| --- | --- |
| [importer](scripts/importer) | PDF and Markdown extraction, source fingerprints, evidence and reconciliation |
| [retrieval](scripts/retrieval) | Candidate ranking, semantic search and historical evaluation |
| [catalog](scripts/catalog) | Working models, validation, SQLite, synchronization and catalog commands |
| [review](scripts/review) | Drafts, decisions, corrections, comparisons and audit |
| [publication](scripts/publication) | Public schemas, conversion, site records and staged exports |

The [v2 entry points](scripts/v2) forward existing commands to
`scripts.catalog` and `scripts.retrieval.evaluate`. The workspace, migration
sequence and published schema versions are independent of package names.
