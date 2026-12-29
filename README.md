# Hemvärnets kurskatalog

Import Swedish course catalogs one PDF at a time, review the proposed courses
and sessions, and publish the approved catalog on GitHub Pages.

Run these commands in PowerShell from the repository root.
See [How the importer works](IMPLEMENTATION.md) for diagrams, review examples,
storage locations and [troubleshooting](IMPLEMENTATION.md#troubleshooting).

## Set up once

Use Python 3.12. Create a virtual environment and install the dependencies.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r scripts/requirements.txt
```

For PDF imports, set `OPENAI_API_KEY` in your environment or put this line
in a local `.env` file at the repository root, replacing the placeholder.

```dotenv
OPENAI_API_KEY=your-key-here
```

Keep the key private. PDF processing runs locally. The importer sends
extracted text and selected review examples to OpenAI, which can incur
charges. The first run may download local model weights.

## Import and review

In a new PowerShell window, activate the environment again with
`.\venv\Scripts\Activate.ps1`. **Run the review server to import a PDF.**

```powershell
python -m scripts.review_server
```

1. Open [the local review page](http://127.0.0.1:8765/) if it hasn't opened automatically.
2. Choose **Ladda upp PDF**. Review the courses first, then the sessions.
3. Check **Sparas vid godkännande** before approving. Choose **Slutför dokument**
   when the document is complete. Repeat for the next PDF.

**Granskad katalog** shows completed reviews. Stop the server with Ctrl+C.
Starting it again resumes your local workspace. A new checkout starts from
the two published files in `data/`.

For an existing PDF, **Granska igen** opens saved decisions. **Läs in på nytt**
runs the current extractor again and makes fresh AI requests.
[Compare the review options](IMPLEMENTATION.md#revisiting-a-decision).

## Preview the published site

You can do this without PDFs or an API key. These commands use the JSON
already in `data/`. To preview unpublished reviews, follow the next section.

```powershell
python -m scripts.validate
python -m scripts.build_site
python -m http.server 8000 --bind 127.0.0.1 --directory _site
```

Open [the site preview](http://127.0.0.1:8000/) and stop it with Ctrl+C.

## Audit and publish

Check the completed local reviews. Stop the [audit server](http://127.0.0.1:8766/)
with Ctrl+C before continuing.

```powershell
python -m scripts.validate --reviewed
python -m scripts.catalog audit --serve
```

Stage both files and [preview the proposed publication](http://127.0.0.1:8000/).

```powershell
python -m scripts.catalog export
python -m scripts.build_site --data-dir reports/v2 --output reports/v2/site
python -m http.server 8000 --bind 127.0.0.1 --directory reports/v2/site
```

When satisfied, stop the preview with Ctrl+C and update the local published files.

```powershell
python -m scripts.catalog publish
python -m scripts.validate
git diff --stat -- data
```

Review and commit [courses.json](data/courses.json) and
[sessions.json](data/sessions.json) together. A push to `main` triggers the
[Pages workflow](.github/workflows/pages.yml). Keep PDFs, `.review/`,
`reports/` and `.env` private.

See [working on another computer](IMPLEMENTATION.md#continue-on-another-computer),
[backups](IMPLEMENTATION.md#backups-and-recovery) and
[historical evaluation](IMPLEMENTATION.md#historical-evaluation).
