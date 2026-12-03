import importlib.util
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

spec = importlib.util.spec_from_file_location("Navigate", Path(__file__).resolve().parents[4] / "Navigate.py")
navigator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(navigator)
md2html = navigator.md2html


class NavigatorLinkTests(unittest.TestCase):
    def test_relative_links_and_images_use_source_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "docs" / "current-state"
            source.mkdir(parents=True)
            nav = root / ".navigate"
            nav.mkdir()
            document = source / "audit.md"
            document.write_text(
                "[README](../../README.md#setup)\n\n"
                "[Papers](../../SamplePapers/Paper_Metadata.md?view=1#entry)\n\n"
                "![Diagram](../images/project%20diagram.png)\n",
                encoding="utf-8",
            )
            output = Path(md2html(str(nav), str(document), document.name))
            html = output.read_text(encoding="utf-8")
            self.assertIn('href="../README.md#setup"', html)
            self.assertIn('href="../SamplePapers/Paper_Metadata.md?view=1#entry"', html)
            self.assertIn('src="../docs/images/project%20diagram.png"', html)
            self.assertEqual(
                (nav / unquote(urlsplit('../README.md#setup').path)).resolve(),
                root / 'README.md',
            )

    def test_external_and_page_local_links_are_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            document = root / "source.md"
            nav = root / ".navigate"
            nav.mkdir()
            document.write_text(
                "[Web](https://example.com/a?q=1#part)\n\n"
                "[Email](mailto:test@example.com)\n\n"
                "[Anchor](#section)\n\n"
                "[Absolute](/shared/file.pdf)\n",
                encoding="utf-8",
            )
            html = Path(md2html(str(nav), str(document), document.name)).read_text(encoding="utf-8")
            for link in ("https://example.com/a?q=1#part", "mailto:test@example.com", "#section", "/shared/file.pdf"):
                self.assertIn(f'href="{link}"', html)


if __name__ == "__main__":
    unittest.main()
