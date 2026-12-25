# Hemvärnets kurskatalog

The maintained catalog has two files. [Courses](data/courses.json) stores syllabi
and their course codes. [Sessions](data/sessions.json) stores scheduled
occurrences, their course links, and separately dated parts. Keep the two JSON
files under version control. The original catalogs live in the ignored
`input/` directory, and can be removed after import without affecting either JSON
file.

## Setup

Run commands from the repository root. In an activated Python 3.12 environment:

```powershell
python -m pip install -r scripts/requirements.txt
```

PDF extraction uses Docling and the OpenAI API. Set `OPENAI_API_KEY` and, if
needed, `OPENAI_EXTRACT_MODEL` in the environment or an ignored `.env` file.
The default model is `gpt-6-luna`, carried over from the previous importer.
Extraction sends parsed catalog text to the API. Validation, CSV edits and
pruning work without the original PDFs or credentials.

## Review PDFs locally

Start the local server from the repository root.

```powershell
python -m scripts.review_server
```

Open [the review page](http://127.0.0.1:8765/). A new workspace starts
empty and subsequent launches resume it. Back up the ignored `.review/`
directory to retain PDFs, drafts, saved decisions and version history.
The working review catalog lives in `.review/catalog.json`. Use **Granska igen**
for lasting review corrections. Replaying a review can replace manual changes
to this file. For manual edits to the published catalog, export first, edit
`data/courses.json` or `data/sessions.json`, then run `python -m scripts.validate`.
The next export replaces both files. The review server does not read edits back
from `data/`. Generated files under `_site/` are rebuilt from those two files.

**Nya kursplaner** shows possible new courses. **Nya kurstillfällen** shows
new scheduled occurrences, including new dates for existing courses.
Deleting `.review/` discards decisions but leaves `.cache/extractions/` intact.
On upload the server checks labeled PDF syllabus tables for missing entries.
When using cached data, it recovers available sections locally and marks
incomplete proposals for review. Proposals appear in estimated PDF page order.

1. Choose **Ladda upp PDF** and select one catalog. The browser sends the
   file to the server on this computer only. The review server does not
   scan `input/`. Extraction starts automatically. A cached PDF
   reuses the extraction. For a new PDF, parsed text goes to the configured
   AI service. Use **Dölj PDF** to hide the adjacent source pane.
   The progress bar tracks the current step. During AI analysis you can
   see the current text section, running counts and elapsed import time.
   Refreshing the page reconnects to an import running on the same server.
2. When earlier reviews exist, the server automatically sends changed
   matches, ambiguous links and proposals with relevant corrections to the
   configured AI service. It sends a shortlist of candidates and caches
   comparisons separately from extraction. Even a cached PDF can trigger
   new comparisons. Reopening a completed review restores its decisions.
   If the service is unavailable the proposals remain open for manual review.
   Use **AI-bedömning** to retry or compare with a different selected record.
   AI suggestions never approve a record.

   For an update, the last document added takes precedence regardless of
   its filename or publication year. Red and green show the differences
   between the earlier record and the latest PDF. The editable field under
   **Sparas vid godkännande** shows the result. Choose **Använd tidigare**,
   **Använd senaste** or edit it directly. Inspect any proposed merge
   before choosing **Använd förslag**.
   Only verbatim sentences from the same field of the two records are offered.
   Filter by **Motsägelser att granska** to review conflicting facts. Check
   the result and confirm it before approval. These items cannot be bulk approved.

   For recognized PDF chapters, **Kursgrupp** comes from the heading above
   the syllabus. A valid past **Fastställd** date takes precedence without
   a date warning. A two-digit year can reuse an earlier reviewed date
   when its year suffix, month and day all match. Changes between
   *Utbildningsgrupp* and *MR-grupp* alone do not trigger a conflict.

   If the prerequisite wording is unchanged, the importer prefers the
   previously reviewed grouping and links. For abbreviated references in
   prerequisites or follow-on courses, it can reuse an unambiguous link
   already reviewed for that course. New conditions and explicit code
   changes remain visible. A reviewed spelling correction applies only
   when the same original title returns under the same course code.
3. Use **Osäkra fält** to find flagged proposals. Select a field name to
   toggle its marker. The local preview shows the estimated source page.
   Use the page and zoom controls or **Hämta PDF** for the original file. Edit
   prerequisites and follow-on courses by searching for a name or code.
   Type a name directly for an unlisted course. Use **Ny kravgrupp** for
   another requirement and **Kurs i gruppen** for members of an AND/OR group.
   For a merge, select an existing record and choose which values to keep.
   The comparison shows changed and marked fields by default. Choose **Visa
   även oförändrade fält** to see everything. When correcting a course code,
   select **Använd den angivna kurskoden som huvudkod**. The previous code
   becomes an alias and linked sessions keep the code printed in the PDF.
   Leave it unchecked to keep the existing primary code.
   If a syllabus field is missing from the new PDF, the old value is
   prefilled. Choose **Ta bort befintligt värde** to clear it. The review
   workspace records the earlier sources of retained fields. A new set of
   prerequisites or a new reading list replaces the corresponding field as
   a whole.
4. Choose **Godkänn**, **Avvisa** or **Spara till senare** to save. Clearing
   the last marker and approving clears the original extraction comment.
   An edited comment or remaining marker keeps the record flagged. **Nya utan
   markeringar** filters to new proposals eligible for bulk approval. The bulk
   button applies only to eligible items in the current search and filter. Resolve
   deferred items before choosing **Slutför dokument**. That saves accepted
   records together in the local working catalog. **Granskad katalog** opens
   its website preview. The next document uses these accepted records.
5. To replace both repository data files with the completed working catalog,
   run `python -m scripts.review_server --export`. This includes only finished
   documents when starting fresh. A backup goes to `.review/before-export.json`.
   Check the Git diff before committing.

On completion, the importer rechecks links throughout the working catalog.
It stores a unique match as `{"kurskod":"…"}` and an uncoded reference as
`{"kursbenamning":"…"}`. Unresolved explicit codes retain any source name.
The website looks up current names at build time. Conditions and AND/OR groups
are preserved. The workspace remembers approved code corrections, course groups
and unambiguous replacements of a name with a code. Conflicting corrections
require review. This works locally even when the PDF extraction is cached.

### Combined courses

For a syllabus covering several courses, enter `MAHGK2011230 | MAHFK2011181`
in **Kurskod** or choose **Kombinera källkoder** when the PDF lists both.
Check the names and choose **Godkänn**. This saves the combined syllabus
separately and preserves each individual syllabus. Leave **Alternativa koder**
empty. Use that field only for other codes identifying the same course.

For each matching session, **Kopplade kurskoder** accepts the same pipe
syntax or one code per line. Sessions store the codes separately. The site
links a session to the combined syllabus when its full set of codes matches,
regardless of order, and to each available individual syllabus.

Review courses first. Course decisions refresh links on undecided sessions,
including corrections and combinations. You can override a suggestion before
approval. Saved and deferred sessions keep their edits. A separate module
and a combined course starting on the same day can be distinct sessions.
For requirements such as “Kurs 1–2”, the importer checks the printed levels
against individual course names and reviewed abbreviations. It keeps
alternative requirements separate.

**Kod i källan** preserves the PDF value. Use **Kopplade kurskoder** to
search for a syllabus or enter a code. Unknown codes stay in
`olosta_kurskoder` and are checked again on completion of later documents.
A name match can suggest a different code. Check the original and the
level before approving an alias. An alias identifies the same syllabus,
while a combined course covers several distinct syllabi.

### Revisiting a decision

Under **Granskade dokument**, choose **Granska igen** or upload the same PDF
again. Choose **Avvisade** to find rejected records. Change the decision and
finish again. The form compares against the catalog as it stood before that
document. Later decisions are replayed in order. A conflict leaves the
completed catalog unchanged. **Stäng utkast** discards unfinished edits.
A changed PDF has a new content hash and starts a separate review.

## Direct imports for maintenance

These commands operate directly on the repository data and bypass the review workspace.

Preview the import, optionally keeping the full proposal as a local report.

```powershell
python -m scripts.import_courses "input/your-catalog.pdf" --report reports/courses.json
python -m scripts.import_sessions "input/your-catalog.pdf" --report reports/sessions.json
```

Each command accepts one or more PDF paths. Add `--apply` to save eligible new
records. A mixed catalog can be supplied to both commands. Run the syllabus
import first if the schedule includes new courses. Cached extraction is stored
under `.cache/catalog/`. Use `--refresh` to extract again.

- **Courses.** The report shows proposed changes with the current and incoming
  records. For an update, repeat the import with the selected PDF and
  `--accept-update COURSE_CODE --apply`. This retains the canonical code,
  approved aliases, omitted fields and source history. For a selective update, edit the
  existing syllabus in `courses.json` and add the source to
  `kallor` as appropriate. Record only verified aliases in
  `alternativa_kurskoder`. The `raw_kurskoder` field preserves historical source
  values. Set `aktiv` to `false` when you retire a course. Before permanently
  deleting a course, review its session links and syllabus references.
- **Sessions.** Review possible matches in the report. If the PDF describes a
  change to an existing session, edit that session by ID. If it is a separate
  occurrence, repeat the import with `--accept-new SESSION_ID --apply`, using
  the candidate ID from the report. A session can be stored with an empty list
  of linked courses while its source code is being checked. Add or correct the
  link after reviewing the source, using the course's canonical code.
- **Past or cancelled sessions.** Set `installd` to `true` for a cancellation.
  To preview pruning, run
  `python -m scripts.import_sessions --prune-before 2026-01-01`. Add
  `--apply` to remove the listed sessions. A session with a missing end date
  or any undated part is preserved. The cutoff is exclusive.

Both importers preserve the existing records when an input PDF is absent.
Review a proposed change and edit the stored record to retain its identity.
In the schedule, `ansokningsstatus` records what the source said. Use
`application_status(session, today)` in `scripts/catalog.py` to get the
current status when displaying it.

## Edit sessions in a spreadsheet

```powershell
python -m scripts.sessions_csv export reports/sessions.csv
python -m scripts.sessions_csv import reports/sessions.csv
python -m scripts.sessions_csv import reports/sessions.csv --apply
```

Export to a fresh filename to keep any previous spreadsheet edits.

Import the CSV into Excel as UTF-8 comma-delimited text. Keep the columns typed
as text, especially IDs, course codes, dates and weeks. Save as a UTF-8 CSV using
a comma delimiter. Use `YYYY-MM-DD` for dates, `true` or `false` for flags,
and `|` between multiple course codes. Preserve the `session_id` and
`revision` columns from the export. An edited row based on stale data is
rejected so that it cannot overwrite a more recent change. Removing a row from
the CSV leaves the session in the catalog. For edits to course parts or other
nested data, edit the session's JSON directly.

## Validate and review

```powershell
python -m scripts.validate --report reports/catalog-review.json
python -m unittest discover -s tests -v
```

Validation reports structural errors separately from records that need source
review, including unresolved courses and ambiguous historical codes. Errors
give a nonzero exit status. Check the report before publishing the catalog.
PDFs, the local baseline backup, caches and review reports are ignored by Git.

## Website and GitHub Pages

Build and preview the Swedish catalog from the repository root.

```powershell
python -m scripts.build_site
python -m http.server 8000 --bind 127.0.0.1 --directory _site
```

Open [the local catalog](http://127.0.0.1:8000/). Keep the server running in
that terminal while browsing. Double-clicking `site/index.html` or
`_site/index.html` opens it as a `file://` URL, where the browser blocks the
JavaScript module and catalog data request.

The same build works under a
GitHub Pages project path such as `/hvkurs/`. The site lists active courses
and opens the session view with upcoming sessions selected. Choose **Alla**
to see past and cancelled sessions. Courses can be opened and shared by URL.

On GitHub, set **Settings → Pages → Build and deployment → Source** to
**GitHub Actions**. The [Pages workflow](.github/workflows/pages.yml) validates
and builds on pull requests, then deploys pushes to `main`. It can also be run
manually from **Actions → Course catalog**.

The Pages artifact contains only the static site and the generated public
catalog. The build omits local provenance, internal review notes, raw values
and contact email addresses. If the repository itself is public, any
committed data is separately visible through GitHub.
