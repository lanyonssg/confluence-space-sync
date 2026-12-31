"""HTML to storage format. Run as in test_sync.py."""
import contextlib
import io
import sys
import unittest
from pathlib import Path

from fake_confluence import parse_storage

sys.path.insert(0, str(Path(__file__).parent.parent))
from sync.storage import to_storage  # noqa: E402


def resolve(href):
    if href.startswith("page"):
        return "page", "Page", ""
    return ("url", href) if href.startswith("http") else None


def convert(html):
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        result = to_storage(html, resolve, "a.md")
    parse_storage(result)
    return result, log.getvalue()


class StorageTest(unittest.TestCase):
    def test_conversion(self):
        for html, storage in {
            "plain <b>text</b>": "<p>plain <b>text</b></p>",
            "<p>a<br>b &amp; c&nbsp;&lt;d></p>": "<p>a<br />b &amp; c\u00a0&lt;d&gt;</p>",
            "<ul><li>a<li>b</ul>": "<ul><li>a</li><li>b</li></ul>",
            "<ul><li>a<ul><li>b</ul><li>c</ul>": "<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>",
            "<p>a<p>b": "<p>a</p><p>b</p>",
            "<b>a</p></b></i>": "<p><b>a</b></p>",
            '<h2 id="x">T</h2>': '<h2><ac:structured-macro ac:name="anchor"><ac:parameter ac:name="">x</ac:parameter></ac:structured-macro>T</h2>',
            "<div>a<p>b</p>c</div><section><div>d</div></section>": "<p>a</p><p>b</p><p>c</p><p>d</p>",
            "<script>1 < 2</script><style>a{}</style><!-- c --><?php 1 ?>": "",
            "<s>a</s> <kbd>b</kbd> <mark>c</mark>": "<p><del>a</del> <code>b</code> c</p>",
            '<li><input type="checkbox" disabled checked>a</li>': "<li>\u2611 a</li>",
            '<table><thead><tr><th style="x">a<th>b<tbody><tr><td colspan="2">c</table>':
                '<table><tbody><tr><th>a</th><th>b</th></tr><tr><td colspan="2">c</td></tr></tbody></table>',
            '<a href="page"><em>x</em></a>': '<p><ac:link><ri:page ri:content-title="Page" /><ac:link-body><em>x</em></ac:link-body></ac:link></p>',
            '<img src="https://e.x/a.png" alt="A" width="10">': '<p><ac:image ac:alt="A" ac:width="10"><ri:url ri:value="https://e.x/a.png" /></ac:image></p>',
            "<dl><dt>a<dd>b</dl>": "<p><strong>a</strong></p><p>b</p>",
            "a<!-- lanyon:table_of_contents -->b": '<p>a</p><ac:structured-macro ac:name="toc"></ac:structured-macro><p>b</p>',
            "<details><summary>More</summary>x</details>":
                '<ac:structured-macro ac:name="expand"><ac:parameter ac:name="title">More</ac:parameter>'
                "<ac:rich-text-body><p>x</p></ac:rich-text-body></ac:structured-macro>",
            "a\x0bb": "<p>ab</p>",
        }.items():
            with self.subTest(html):
                self.assertEqual(convert(html), (storage, ""))

    def test_code(self):
        result, _ = convert('<pre><code class="language-python">if a &lt; b:\n    c = "]]&gt;"\n</code></pre>')
        self.assertEqual(result, (
            '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">py</ac:parameter>'
            '<ac:plain-text-body><![CDATA[if a < b:\n    c = "]]]]><![CDATA[>"]]></ac:plain-text-body></ac:structured-macro>'
        ))
        self.assertNotIn("language", convert('<pre><code class="language-nope">x</code></pre>')[0])

    def test_what_is_lost(self):
        result, log = convert('<p>a <iframe src="x"></iframe><a href="b">c</a></p>')
        self.assertEqual(result, "<p>a c</p>")
        self.assertIn("a.md has <iframe>, which Confluence can't show", log)
        self.assertIn("Set `url` in _config.yml", log)


if __name__ == "__main__":
    unittest.main()
