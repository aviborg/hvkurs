# Hemvärnets kurskatalog

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines in Swedish.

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

## Import PDFs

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
  records. For a full replacement, repeat the import with the selected PDF and
  `--accept-update COURSE_CODE --apply`. This retains the canonical code,
  approved aliases and source history. For a partial update, edit the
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

