import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from hvkurs_public.contracts import schemas
from hvkurs_public.common import PUBLIC_FILES, write_json
from scripts import build_site


class WebsiteTest(unittest.TestCase):
    def test_schemas_current(self):
        with tempfile.TemporaryDirectory() as temp:
            schemas(Path(temp))
            for name in ("courses.schema.json","sessions.schema.json","relationships.schema.json"):
                saved = Path(__file__).resolve().parents[1] / "schemas/v2" / name
                self.assertEqual(json.loads((Path(temp)/name).read_bytes()),json.loads(saved.read_bytes()))

    def test_build(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "data"
        for name in PUBLIC_FILES:
            write_json(folder / name, [])
        output = root/"site"
        with patch.object(sys,"argv",["build_site","--data-dir",str(folder),"--output",str(output)]):
            build_site.main()
        self.assertEqual(json.loads((output/"catalog.json").read_bytes()),{"courses": [], "sessions": []})
        page = (output/"index.html").read_text(encoding="utf-8")
        url = "https://aviborg.github.io/hvkurs/"
        self.assertIn(f'rel="canonical" href="{url}"', page)
        sitemap = ElementTree.parse(output/"sitemap.xml")
        self.assertEqual(sitemap.findtext("{*}url/{*}loc"), url)
        self.assertIn('href="favicon.svg"', page)
        self.assertTrue((output/"favicon.svg").is_file())
        verification = "googleaf21eb2c32c617b2.html"
        self.assertEqual((output/verification).read_bytes(), (build_site.ROOT/"site"/verification).read_bytes())
