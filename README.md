# Hemvärnets kurskatalog

[Öppna Hemvärnets kurskatalog](https://aviborg.github.io/hvkurs/)

This repository builds and deploys the public course website. PDF import,
review and export live in [hvkurs-import](https://github.com/aviborg/hvkurs-import).

## Build and preview

Run from the repository root with Python 3.12 in PowerShell.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r scripts/requirements.txt
python -m scripts.validate
python -m scripts.build_site
python -m http.server 8000 --bind 127.0.0.1 --directory _site
```

Open [the preview](http://127.0.0.1:8000/). Stop it with Ctrl+C.

## Published catalog

Keep [courses](data/courses.json), [sessions](data/sessions.json) and
[relationships](data/relationships.json) together in one change. The importer
can update these files in a local website checkout after review. Inspect the
diff and submit a pull request here. The [Pages workflow](.github/workflows/pages.yml)
tests the site and validates the data before deploying from `main`.
The [daily cleanup](.github/workflows/prune-sessions.yml) proposes expired
session removals in a separate pull request.

[hvkurs_public](hvkurs_public) contains the models, relationship checks and
conversion to the browser's `catalog.json`. Both the builder and the importer
use this package. Keep [the JSON schemas](schemas/v2) and the model tests
in sync with any format changes.

## Tests

```powershell
python -m unittest discover -s tests -v
node --test worker/index.test.mjs tests/application.test.mjs
```

See [the reporting worker](worker/README.md) for deployment details.

## Course applications

Choose **Skapa ansökan** on a session, check the prefilled details and use
**Skapa blankett** to download an editable PDF. Review all required fields
and send the application yourself. The site does not submit it.

The browser remembers personal details by default. Uncheck the save option
to skip saving changes. **Persondata** lets you clear the saved profile or
transfer it using a JSON file. Both the profile and downloads are unencrypted.
Clearing the profile leaves downloaded files and browser autofill intact.
Course details, notes and the health declaration are excluded from the profile.

The site serves the blank application form at `site/kursansokan.pdf` and loads the bundled pdf-lib 1.17.1 ES module
only when creating a PDF. If the template changes, check its field names
against `site/application.js` and `site/blankett.js` and run
`node --test tests/application.test.mjs`.
