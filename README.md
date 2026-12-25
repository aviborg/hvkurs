# Hemvärnets kurskatalog

Review Swedish course catalogs one PDF at a time, then publish the accepted
syllabi and sessions as a static website. Removing a source PDF from `input/`
does not delete any courses or sessions.

## Start here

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
**Ladda upp PDF**, select one file and review the proposals. No preparation
scripts or files in `input/` are required. Choose **Slutför dokument** before
uploading the next PDF. Open **Granskad katalog** to preview finished reviews.
Stop the server with Ctrl+C. Starting it again resumes the workspace.

### Where changes go

| Location | Contents | How to update it |
| --- | --- | --- |
| `.review/catalog.json` | Working catalog from completed reviews | Finish a document or use **Granska igen** |
| [data/courses.json](data/courses.json) | Exported syllabi, course codes and aliases | Export the reviewed catalog |
| [data/sessions.json](data/sessions.json) | Exported sessions, course links and dated parts | Export the reviewed catalog or apply CSV edits |
| `_site/` | Generated website | Run `python -m scripts.build_site` |

**Back up the entire ignored `.review/` folder.** It also holds uploaded PDFs,
drafts, decisions and the history needed to revisit a review. A new workspace
starts empty, even if `data/` already contains a published catalog. The review
server never imports manual changes from `data/`.

For a correction that should survive future exports, use **Granska igen**.
The next export replaces **both** JSON files, including changes made directly
or through CSV. Keep the two exported files under version control. PDFs,
review history, cached extractions and local reports are ignored by Git.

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

Under **Granskade dokument**, choose **Granska igen** or upload the identical
PDF. Use **Avvisade** or **Behållna befintliga** to find earlier decisions.
This restores the saved proposals and decisions against the catalog as it
stood before that document. It does not rerun extraction. Finishing again
replays later decisions in order. A conflict leaves the completed catalog
unchanged. **Stäng utkast** discards unfinished edits. A PDF with changed
contents starts a separate review.

### What gets sent to AI

The browser uploads the PDF to the local server. Docling extracts text and
tables locally. Extraction sends catalog text to the configured OpenAI API.
Matching and comparison can send selected schedule rows, prior records and
relevant corrections. AI suggestions never approve records.

The importer caches extracted documents by content hash in
`.cache/extractions/`. Comparisons and grouping have separate caches, so a
cached document can still trigger AI requests. Validation, CSV processing
and website builds work offline without PDFs or credentials.

## Check and publish

Before exporting, you can inspect completed reviews without changing either
JSON file. These commands exclude unfinished drafts.

```powershell
python -m scripts.validate --reviewed --report reports/reviewed.json
python -m scripts.sessions_csv export reports/reviewed.csv --reviewed
```

When the working catalog is ready, run the following commands. **The first
command replaces both files in `data/`.** It backs up their previous contents
to `.review/before-export.json`. Check the Git diff before committing.

```powershell
python -m scripts.review_server --export
python -m scripts.validate --report reports/catalog-review.json
python -m scripts.build_site
python -m http.server 8000 --bind 127.0.0.1 --directory _site
```

Validation reports structural errors separately from warnings about unresolved
links, ambiguous codes, dates and duration. Errors cause a nonzero exit status.
The website build runs structural validation automatically. Run
`scripts.validate` separately when you want the warning list.

Open [the local site](http://127.0.0.1:8000/). Browsers block the JavaScript
module and catalog request when opening `index.html` directly via `file://`.
Choose **Alla** to include past and cancelled sessions.

In GitHub, set **Settings → Pages → Build and deployment → Source** to
**GitHub Actions**. The [Pages workflow](.github/workflows/pages.yml) runs
tests and builds on pull requests, then deploys pushes to `main`. You can also
run **Actions → Course catalog** manually on `main`. The artifact contains the
static site and generated public catalog. It omits local provenance, internal
review notes and contact email fields. Committed JSON is separately visible
if the repository is public.

## Optional spreadsheet edits

The default CSV commands operate on **`data/`**. The review workspace remains
unchanged. Export a fresh file with a new filename. Older CSV layouts need
a new export.

```powershell
python -m scripts.sessions_csv export reports/sessions.csv
```

Open as UTF-8 comma-delimited text. Keep IDs, dates, weeks and codes formatted
as text. Save in the same format.

- Keep `session_id` and `revision` intact. Use `YYYY-MM-DD` dates and
  `true` or `false` flags. Removing a row from the CSV leaves the session
  in the catalog.
- Separate multiple `kurskoder` with `|`. Approved aliases resolve to primary
  codes. Unknown codes go to `olosta_kurskoder`. Check both columns in the
  preview. CSV edits do not create courses or aliases.
- Each session has one row. Edit existing parts in columns such as
  `del_1_benamning`, `del_1_dagar`, `del_1_vecka`, `del_1_startdatum` and `del_1_slutdatum`.
  Calculated overall dates follow those parts. For a session without parts,
  edit `startdatum` and `slutdatum` directly. The year follows a changed start.
- Leave `raw_kurskod`, `datum_raw`, `ansokan_raw` and each part's
  `datum_raw` unchanged. They preserve the source text.

Preview the changes first. Only the second command writes to `data/sessions.json`.
Edited rows based on stale values are rejected.

```powershell
python -m scripts.sessions_csv import reports/sessions.csv
python -m scripts.sessions_csv import reports/sessions.csv --apply
```

## Maintenance and tests

Use the review server for all PDF imports. To retire a course without
losing it, set `aktiv` to `false`. Mark a cancelled session with `installd`.

Run the automated tests from the repository root.

```powershell
python -m unittest discover -s tests -v
```
