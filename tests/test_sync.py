"""Builds sites with Lanyon and syncs them to a stand-in for Confluence.

Run: PYTHONPATH=../lanyon/src python3 -m unittest discover tests
"""
import contextlib
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lanyon.site import build_site

from fake_confluence import FakeConfluence

REPOSITORY = Path(__file__).parent.parent
MARKDOWN = """
def register(lanyon):
    lanyon.file_type(".md", lambda content, page, site: "<p>" + content.strip() + "</p>", output=".html")
"""
SECRETS = {"CONFLUENCE_EMAIL": "me@example.com", "CONFLUENCE_API_TOKEN": "secret"}


def md(title, body="text", **keys):
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in {"title": title, **keys}.items()) + f"---\n{body}\n"


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.src = self.tmp / "src"
        self.confluence = FakeConfluence()
        self.addCleanup(self.confluence.close)
        self.env = dict(SECRETS)
        plugins = self.src / "_plugins"
        shutil.copytree(REPOSITORY / "sync", plugins / "sync", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(REPOSITORY / "confluence_space_sync.py", plugins / "z_sync.py")
        self.write({"_plugins/markdown.py": MARKDOWN})
        self.configure()

    def configure(self, extra="", spaces="DOCS: docs"):
        self.write({"_config.yml": (
            f"url: https://site.example\ncollections:\n  docs:\n  other:\n{extra}\n"
            f"confluence-space-sync:\n  url: {self.confluence.url}/\n  spaces:\n    {spaces}\n"
        )})

    def write(self, files):
        for name, text in files.items():
            path = self.src / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def remove(self, name):
        (self.src / name).unlink()

    def build(self, incremental=False):
        self.confluence.writes.clear()
        log = io.StringIO()
        environ = {k: v for k, v in os.environ.items() if not k.startswith("CONFLUENCE_")}
        with contextlib.redirect_stdout(log), mock.patch.dict(os.environ, {**environ, **self.env}, clear=True):
            build_site(str(self.src), str(self.tmp / "out"), incremental, str(self.tmp / "cache.json"))
        return log.getvalue()

    def titles(self):
        return sorted(page["title"] for page in self.confluence.pages.values())

    def parent(self, title):
        return self.confluence.pages[self.confluence.find(title)["parentId"]]["title"]

    def body(self, title):
        return self.confluence.find(title)["body"]

    def test_create_update_remove(self):
        self.write({"docs/a.md": md("A"), "docs/b.md": md("B"), "index.md": md("Home"), "other/c.md": md("C")})
        log = self.build()
        self.assertIn("docs to DOCS: 2 created, 0 updated, 0 unchanged, 0 removed", log)
        self.assertNotIn("WARNING: confluence", log)
        self.assertEqual(self.titles(), ["A", "B", "Space Home"])
        self.assertEqual(self.body("A"), "<p>text</p>")
        a = self.confluence.find("A")["id"]
        self.assertEqual(self.confluence.properties[a]["editor"]["value"], "v2")

        self.assertIn("0 created, 0 updated, 2 unchanged, 0 removed", self.build())
        self.assertEqual(self.confluence.writes, [])

        self.write({"docs/a.md": md("A", "new")})
        self.assertIn("0 created, 1 updated, 1 unchanged, 0 removed", self.build())
        self.assertEqual((self.body("A"), self.confluence.find("A")["id"]), ("<p>new</p>", a))

        self.remove("docs/b.md")
        self.assertIn("0 created, 0 updated, 1 unchanged, 1 removed", self.build())
        self.assertEqual(self.titles(), ["A", "Space Home"])
        self.assertEqual([p["title"] for p in self.confluence.trash.values()], ["B"])

    def test_includes_and_data_are_filled_in(self):
        self.write({
            "_includes/part.md": "shared", "_data/team.yml": "- Ann\n- Bo\n", "_layouts/default.html": "<nav/>{{ content }}",
            "docs/a.md": md("A", "{% include 'part.md' %}{% for name in data.team %} {{ name }}{% endfor %}"),
        })
        self.build()
        self.assertEqual(self.body("A"), "<p>shared Ann Bo</p>")

    def test_pages_written_in_confluence_are_kept(self):
        self.confluence.add("Notes", self.confluence.home)
        self.write({"docs/a.md": md("A"), "docs/b.md": md("B")})
        self.build()
        # A copy has the properties of the original, but isn't Lanyon's.
        copy = self.confluence.add("Copy of B", self.confluence.home)
        self.confluence.properties[copy] = dict(self.confluence.properties[self.confluence.find("B")["id"]])
        self.remove("docs/b.md")
        self.build()
        self.assertEqual(self.titles(), ["A", "Copy of B", "Notes", "Space Home"])

    def test_page_with_the_same_title_is_taken_over(self):
        id_ = self.confluence.add("a", self.confluence.home)
        self.write({"docs/a.md": md("A")})
        self.assertIn("A updated (it was already in Confluence", self.build())
        self.assertEqual(self.confluence.pages[id_]["body"], "<p>text</p>")
        self.assertIn("1 unchanged", self.build())

    def test_renames_keep_the_page(self):
        self.write({"docs/a.md": md("A"), "docs/b.md": md("B")})
        self.build()
        a, b = self.confluence.find("A")["id"], self.confluence.find("B")["id"]
        self.write({"docs/a.md": md("New title")})
        self.remove("docs/b.md")
        self.write({"docs/moved.md": md("B")})
        self.assertIn("0 created, 2 updated, 0 unchanged, 0 removed", self.build())
        self.assertEqual((self.confluence.find("New title")["id"], self.confluence.find("B")["id"]), (a, b))
        self.assertIn("2 unchanged", self.build())

    def test_changes_made_in_confluence_are_replaced(self):
        self.write({"docs/a.md": md("A")})
        self.build()
        self.confluence.edit(self.confluence.find("A")["id"], "<p>edited</p>")
        self.assertIn("A updated (this replaces changes made in Confluence)", self.build())
        self.assertEqual(self.body("A"), "<p>text</p>")
        self.confluence.find("A")["parentId"] = None
        self.assertIn("1 updated", self.build())
        self.assertEqual(self.parent("A"), "Space Home")

    def test_folders(self):
        self.write({
            "docs/setup/linux/arch.md": md("Arch"), "docs/setup/index.md": md("Setup"), "docs/a.md": md("A"),
            "docs/setup/mac.md": md("Mac"),
        })
        self.build()
        parents = {title: self.parent(title) for title in ("Arch", "Setup", "A", "Mac")}
        self.assertEqual(parents, {"Arch": "Setup", "Mac": "Setup", "Setup": "Space Home", "A": "Space Home"})
        self.write({"docs/index.md": md("Docs"), "docs/setup/linux/index.md": md("Linux")})
        self.remove("docs/setup/index.md")
        self.build()
        parents = {title: self.parent(title) for title in ("Arch", "Linux", "A", "Mac", "Docs")}
        self.assertEqual(parents, {"Arch": "Linux", "Linux": "Docs", "Mac": "Docs", "A": "Docs", "Docs": "Space Home"})
        self.assertIn("5 unchanged", self.build())

    def test_links(self):
        self.write({
            "docs/a.md": md("A & co", " ".join(f'<a href="{href}">x</a>' for href in (
                "sub/b.md#top", "/docs/sub/b/", "https://site.example/docs/sub/b/", "../index.md", "#here", "https://else.example/?a=1&b=2",
            )) + '<img src="pic.png">'),
            "docs/sub/b.md": md("B", '<a href="../a.md">x</a>'), "docs/pic.png": "", "index.md": md("Home"),
        })
        self.build()
        to_b = '<ri:page ri:content-title="B" /><ac:link-body>x</ac:link-body></ac:link>'
        self.assertEqual(self.body("A & co"), "<p>" + " ".join([
            f'<ac:link ac:anchor="top">{to_b}', f"<ac:link>{to_b}", f"<ac:link>{to_b}",
            '<a href="https://site.example/">x</a>',
            '<ac:link ac:anchor="here"><ac:link-body>x</ac:link-body></ac:link>',
            '<a href="https://else.example/?a=1&amp;b=2">x</a>',
        ]) + '<ac:image><ri:url ri:value="https://site.example/docs/pic.png" /></ac:image></p>')
        self.assertIn('ri:content-title="A &amp; co"', self.body("B"))

    def test_same_title_twice(self):
        self.write({"docs/a.md": md("A"), "docs/b.md": md("a"), "docs/c.md": md("C")})
        log = self.build()
        self.assertIn("docs/b.md isn't synced, because it has the same title as docs/a.md", log)
        self.assertEqual(self.titles(), ["A", "C", "Space Home"])

    def test_empty_collection_removes_nothing(self):
        self.write({"docs/a.md": md("A")})
        self.build()
        self.remove("docs/a.md")
        self.write({"index.md": md("Home")})
        self.assertIn("docs has no pages, so none were removed", self.build())
        self.assertEqual(self.titles(), ["A", "Space Home"])

    def test_incremental(self):
        self.write({"docs/index.md": md("Docs"), "docs/a.md": md("A"), "docs/b.md": md("B")})
        self.build(incremental=True)
        self.assertIn("nothing to sync", self.build(incremental=True))
        self.write({"docs/a.md": md("A", "changed text")})
        self.assertIn("0 created, 1 updated, 2 unchanged, 0 removed", self.build(incremental=True))
        self.assertEqual(self.parent("A"), "Docs")

    def test_dry_run_and_no_credentials(self):
        self.write({"docs/a.md": md("A"), "docs/b.md": md("B"), "docs/sub/index.md": md("Sub"), "docs/sub/c.md": md("C")})
        self.build()
        self.remove("docs/b.md")
        self.write({"docs/a.md": md("A", "new"), "docs/new/index.md": md("New"), "docs/new/d.md": md("D")})
        self.env["CONFLUENCE_DRY_RUN"] = "1"
        log = self.build()
        for line in ("A would be updated", "D would be created", "B would be moved to the trash", "(dry run): 2 created, 1 updated, 2 unchanged, 1 removed"):
            self.assertIn(line, log)
        self.assertEqual(self.confluence.writes, [])
        self.env = {}
        self.assertIn("not syncing, because CONFLUENCE_EMAIL", self.build())

    def test_problems(self):
        self.write({"docs/a.md": md("A")})
        self.env["CONFLUENCE_API_TOKEN"] = "wrong"
        log = self.build()
        self.assertIn("didn't accept the email address and API token", log)
        self.assertNotIn("wrong", log)
        self.env = dict(SECRETS)
        self.confluence.busy = 3
        self.assertIn("1 created", self.build())
        self.configure(spaces="NOPE: docs")
        self.assertIn("no space with the key NOPE", self.build())
        self.configure(spaces="DOCS: dosc")
        self.assertIn("'dosc', which isn't a collection", self.build())
        self.assertEqual(self.confluence.writes, [])

    def test_one_page_failing(self):
        self.write({"docs/a.md": md("A"), "docs/b.md": md("B")})
        self.build()
        self.write({"docs/a.md": md("B"), "docs/b.md": md("C")})  # A can't be B until B is C
        self.assertIn("docs/a.md (B) could not be updated: Confluence answered 400", self.build())
        self.assertIn("1 updated, 1 unchanged", self.build())
        self.assertEqual(self.titles(), ["B", "C", "Space Home"])


if __name__ == "__main__":
    unittest.main()
