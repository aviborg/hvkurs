# Hemvärnets kurskatalog

Review Swedish course catalogs one PDF at a time, then publish the accepted
syllabi and sessions as a static website.

## Start here

The review server, site builder and validation commands are unchanged.
The catalog CLI is now `python -m scripts.catalog`. Existing commands
using `python -m scripts.v2` and `python -m scripts.v2.evaluate` still work.
The package changes require no database or file migration.

From the repository root, install the dependencies once in a Python 3.12
environment. In PowerShell you can create and activate one with these commands.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r scripts/requirements.txt
```

Set `OPENAI_API_KEY` in the environment or an ignored `.env` file. To override
the configured default (`gpt-6-luna`), set `OPENAI_EXTRACT_MODEL`.

**For normal PDF imports, run just this command.**

```powershell
python -m scripts.review_server
```

The server opens [the local review page](http://127.0.0.1:8765/). Choose
**Ladda upp PDF**, select one file and review the proposals. Choose **Slutför dokument** before
uploading the next PDF. Open **Granskad katalog** to preview finished reviews.
Stop the server with Ctrl+C. Starting it again resumes the workspace.

**A new checkout starts from both files in `data/`.** The review server
validates `courses.json` and `sessions.json` together, then loads them into
local SQLite. They supply the earlier courses, aliases, prerequisites,
variants and sessions for matching and AI comparison. A new clone has no
local PDF history, so **Granskade dokument** is empty until you complete a
local review. Check **Granskad katalog** to see the imported records.

### Continue on another computer

1. On the first computer, finish the review, [export, preview and publish](#audit-and-publish).
   Commit and push the code and **both** files in `data/` together. Staging
   under `reports/v2/` alone does not update the files in Git.
2. Clone or pull that commit on the next computer, install the dependencies
   and configure the API key locally. Run `python -m scripts.review_server`.
   Check the preview and upload the next PDF. Earlier PDFs are unnecessary.
3. Before continuing on the first computer, pull the updated pair and start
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
Resolve Git conflicts and keep the JSON pair consistent before restarting.
Only published facts travel between machines. Source excerpts, PDFs, drafts,
review history and private error reports stay local.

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

### Where changes go

| Location | Contents | How to update it |
| --- | --- | --- |
| `.review/v2/catalog.sqlite3` | Private catalog, drafts, evidence and decisions | Finish a document or save a correction |
| `.review/v2/pdf/` | Uploaded PDFs | Upload through the review page |
| `.review/v2/backups/` | Database copies with matching JSON manifests | Created after a completed revision |
| `reports/v2/` | Staged files and private reports | Run `python -m scripts.catalog export` |
| [data/courses.json](data/courses.json), [data/sessions.json](data/sessions.json) | Published courses, variants and sessions | Run `python -m scripts.catalog publish` after checking the preview |
| `_site/` | Generated website | Run `python -m scripts.build_site` |

**Back up the entire ignored `.review/` folder** outside the checkout.
The database copy alone omits the PDF files. To check a backup, keep its
matching JSON manifest beside it and run `python -m scripts.catalog verify-backup`
with the path to the backup SQLite file.

### Start a separate verification run

For a clean verification run **only**, use this command on the first start.

```powershell
python -m scripts.review_server --empty
```

This skips the published baseline and refuses to reset an existing workspace.
Resume with the normal command, without `--empty`. To preserve an existing run, 
stop the server and archive the
whole `.review/` folder outside the active workspace. Keep its caches, PDFs,
backup manifests and database together. The ignored `.review_old/`,
`.cache_old/` and `reports_old/` folders are private archives. Leave existing
archives intact. The importer ignores them.

Upload one PDF at a time. Review each
document before continuing. Compare against the archived run after review
so previous decisions do not influence the new extraction. Keep the
published files unchanged until you have verified the new catalog.
If the run intentionally replaces an existing catalog, its first publication
requires `python -m scripts.catalog publish --replace` after export and preview.
This replaces the entire previous pair, even if you reviewed only a few PDFs.
It cannot bypass a change to the files since synchronization. Use ordinary
`publish` on subsequent runs and on the second computer.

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

### Incremental imports and local search

Each recognized syllabus has a Markdown file under
`.review/v2/extraction/<version>/.cache/syllabuses/<pdf-hash>/`. The importer
fingerprints the chapter, title, metadata and sections. It also indexes
schedule rows with their table headings. A different chapter, ambiguous
identity or structural change requires full extraction. **Läs in på nytt**
deliberately bypasses reuse for the selected PDF.

An identical source with a unique, still-current accepted record can appear
as **Återanvänd** in the draft. Check it or change its decision before
finishing. Older reviews without saved fingerprints require confirmation
when the importer reconstructs their source from a local PDF. Only independent
changed fields can be extracted separately. Check **Ändrade avsnitt** for
these proposals. The saved token estimate uses 3.5 source characters per
token and excludes prompts, replies, comparisons and retries. The request
counter shows actual API usage.

The first semantic search downloads the weights of
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` from Hugging
Face. Embedding runs locally. The private, rebuildable vector cache is
`.review/v2/embeddings.sqlite3`. Set `HVKURS_EMBED_MODEL=off` for lexical
search only. If the model is unavailable the review page shows the fallback.
Search includes course codes, aliases, names and individual session periods.
Open **Liknande tidigare poster** for examples and earlier corrections.

Run `python -m scripts.retrieval.evaluate` to compare matching against the completed
local reviews. It uses saved proposals and each document's earlier catalog,
withholds that document's decisions until scoring, and builds a temporary
vector cache. It makes no OpenAI calls. Hit counts measure retrieval, not
extraction accuracy. Character savings are estimates for recognized forms.

### What gets sent to AI

The browser uploads the PDF to the local server. For recognized syllabus forms,
the importer reads the PDF text layer directly, including continuation pages.
The local Markdown uses `#` for chapters, `##` for courses and `###` for sections.
Docling handles schedules and other layouts. The importer keeps each syllabus
together when it fits in the 18,000-character limit and repeats the chapter
heading when an AI request begins partway through a chapter.

Extraction sends catalog text to the configured OpenAI API.
Interpretation and comparison can include selected previous examples,
source excerpts, filenames, schedule rows, prior records and corrections. AI suggestions never approve records.

The importer caches extractions and comparisons privately under `.review/v2/`.
A cached extraction may still trigger a comparison request. Set `HVKURS_MAX_CALLS`
(default 60) and `HVKURS_MAX_TOKENS` (default 180000) to adjust automatic
request limits. The last response can exceed the token limit. A failed
comparison leaves a manual review. Retrying an incomplete extraction can
reuse cached chunks.

## Audit and publish

Check the completed SQLite revision locally. The read-only audit at
`http://127.0.0.1:8766/` shows findings with source evidence when available.
Use **Kontrollera först** for priority findings. Stop the audit with Ctrl+C.

```powershell
python -m scripts.validate --reviewed
python -m scripts.catalog audit --serve
```

Stage the two [public JSON arrays](schemas/v2) and build a private preview.
The export reports differences from the previous staging run and refuses
to overwrite manual edits to staged files.

```powershell
python -m scripts.catalog export
python -m scripts.build_site --data-dir reports/v2 --output reports/v2/site
python -m http.server 8000 --bind 127.0.0.1 --directory reports/v2/site
```

Open `http://127.0.0.1:8000/`. When satisfied, stop that server and run the
following commands to update the two tracked JSON files locally.

```powershell
python -m scripts.catalog publish
python -m scripts.validate
python -m scripts.build_site
git diff --stat -- data
```

`publish` checks the staged files, database revision and current `data/`
files. It saves the previous pair under `reports/v2/before-publish/`.
It does not commit, push or deploy. Review and commit both JSON files
together. The Pages workflow builds only from `data/`. Both the review server
and the site builder require the [current public schemas](schemas/v2).
Private PDFs, SQLite files, caches, reports and API credentials stay local.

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

## Check error reports from the website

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

## Maintenance and tests

Use the review server for all PDF imports. To retire a course without
losing it, set `aktiv` to `false`. Mark a cancelled session with `installd`.

Run the automated tests from the repository root.

```powershell
python -m unittest discover -s tests -v
node --test worker/index.test.mjs
```

The second command needs Node.js and tests the
[error report service](worker/README.md) behind **Markera fel** and
**Rapportera fel** on the public website.
