"""Converts a page's HTML to Confluence's storage format.

That is a small set of XHTML elements, plus Confluence's own for links to
pages, images, code blocks and macros. It has to be well-formed XML, or
Confluence rejects the page.
"""
import re
from html import escape
from html.parser import HTMLParser

# What table-of-contents leaves in a page, until the page is finished.
TOC_MARKER = "lanyon:table_of_contents"

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
INLINE = {"a", "b", "strong", "em", "i", "u", "del", "sub", "sup", "code", "br", "img", "input", "small"}
# Elements that Confluence has too.
KEPT = HEADINGS | {
    "p", "blockquote", "ul", "ol", "li", "table", "tr", "th", "td", "hr", "br",
    "strong", "b", "em", "i", "u", "del", "sub", "sup", "code",
}
RENAMED = {"s": "del", "strike": "del", "ins": "u", "kbd": "code", "samp": "code", "tt": "code", "cite": "em", "dd": "p"}
# These only group blocks. What is in them is kept.
CONTAINERS = {
    "address", "article", "aside", "body", "center", "div", "fieldset", "figcaption", "figure", "footer", "form",
    "header", "hgroup", "html", "main", "nav", "search", "section",
}
TABLE_PARTS = {"thead", "tbody", "tfoot", "caption", "colgroup"}
BLOCKS = CONTAINERS | TABLE_PARTS | (KEPT - INLINE) | {"pre", "details", "summary", "dl", "dt", "dd"}
# Not part of the text.
HIDDEN = {"script", "style", "template", "head", "title", "noscript", "link", "meta", "base", "col", "colgroup"}
# Part of it, but Confluence can't show them.
UNSUPPORTED = {
    "audio", "button", "canvas", "embed", "iframe", "math", "object", "picture", "select", "svg", "textarea", "video",
}

# An element that a new one ends if it is still open, and what it is looked for in.
IMPLIED_END = {
    "li": ({"li"}, {"ul", "ol"}),
    "dt": ({"dt", "dd"}, {"dl"}),
    "dd": ({"dt", "dd"}, {"dl"}),
    "tr": ({"tr"}, {"table"}),
    "td": ({"td", "th"}, {"tr", "table"}),
    "th": ({"td", "th"}, {"tr", "table"}),
    "thead": ({"thead", "tbody", "tfoot"}, {"table"}),
    "tbody": ({"thead", "tbody", "tfoot"}, {"table"}),
    "tfoot": ({"thead", "tbody", "tfoot"}, {"table"}),
}

# The languages that Confluence's code block knows, by their usual names.
LANGUAGES = {name: name for name in """
    abap actionscript3 ada applescript arduino autoit bash c c# clojure coffeescript coldfusion cpp css cuda d dart
    delphi diff dockerfile elixir erl fortran go graphql groovy handlebars haskell haxe hcl html java javafx js json jsx
    julia kotlin livescript lua markdown matlab nginx objectivec ocaml octave pascal perl php powershell prolog protobuf
    puppet py qml r racket rst ruby rust sass scala scheme shell smalltalk splunk sql swift tcl tex tsx typescript vb
    verilog vhdl xml xquery yaml
""".split()} | {
    "c++": "cpp", "console": "shell", "cs": "c#", "csharp": "c#", "docker": "dockerfile", "erlang": "erl",
    "golang": "go", "javascript": "js", "md": "markdown", "patch": "diff", "ps1": "powershell", "python": "py",
    "python3": "py", "rb": "ruby", "rs": "rust", "scss": "sass", "sh": "bash", "terraform": "hcl", "ts": "typescript",
    "yml": "yaml", "zsh": "bash",
}

_NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def to_storage(html, resolve, name):
    """resolve(href) is Links.resolve for the page. name is only for messages."""
    parser = _Parser()
    parser.feed(html)
    parser.close()
    writer = _Writer(resolve)
    result = writer.blocks(parser.root.children).strip()
    if writer.lost:
        print(f"WARNING: confluence: {name} has {', '.join(sorted(writer.lost))}, which Confluence can't show")
    if writer.unlinked:
        print(f"WARNING: confluence: {name} has links or images that are only on your site. "
              "Set `url` in _config.yml to its address to keep them")
    return result


class _Element:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = {name: value or "" for name, value in attrs}
        self.children = []  # elements and strings

    def text(self):
        return "".join(
            child if isinstance(child, str) else "\n" if child.tag == "br" else child.text() for child in self.children
        )


class _Parser(HTMLParser):
    """Builds a tree of elements, ending those that HTML allows to be left open."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Element("")
        self.open = [self.root]

    def handle_starttag(self, tag, attrs):
        if tag in BLOCKS:
            self._end({"p"}, BLOCKS - {"p"})
        if tag in IMPLIED_END:
            self._end(*IMPLIED_END[tag])
        element = _Element(tag, attrs)
        self.open[-1].children.append(element)
        if tag not in VOID:
            self.open.append(element)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ("svg", "path", "circle", "rect", "line", "use", "g"):  # HTML ignores the / except in these
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        self._end({tag}, {"table"} if tag != "table" else set())

    def _end(self, tags, inside):
        """End the innermost open element in tags, unless one in inside is open within it."""
        for i in range(len(self.open) - 1, 0, -1):
            if self.open[i].tag in tags:
                del self.open[i:]
                return
            if self.open[i].tag in inside:
                return

    def handle_data(self, data):
        self.open[-1].children.append(data)

    def handle_comment(self, data):
        if data.strip() == TOC_MARKER:
            self.open[-1].children.append(_Element(TOC_MARKER))


class _Writer:
    def __init__(self, resolve):
        self.resolve = resolve
        self.lost = set()
        self.unlinked = False

    def blocks(self, children):
        """Write children where Confluence expects blocks, so text among them needs a paragraph."""
        result, run = [], []

        def end_run():
            text = self.all(run)
            if text.strip():
                result.append(f"<p>{text.strip()}</p>")
            run.clear()

        for child in children:
            if _has_block(child):
                end_run()
                result.append(self.one(child))
            else:
                run.append(child)
        end_run()
        return "".join(result)

    def all(self, children):
        return "".join(map(self.one, children))

    def one(self, node):
        if isinstance(node, str):
            return _text(node)
        tag = RENAMED.get(node.tag, node.tag)
        if tag in HIDDEN:
            return ""
        if tag in UNSUPPORTED:
            image = next((c for c in node.children if isinstance(c, _Element) and c.tag == "img"), None)
            if tag == "picture" and image:
                return self.one(image)
            self.lost.add(f"<{tag}>")
            return ""
        if tag == TOC_MARKER:
            return _macro("toc")
        if tag == "a":
            return self.link(node)
        if tag == "img":
            return self.image(node)
        if tag == "input":
            if node.attrs.get("type", "").lower() == "checkbox":
                return "\u2611 " if "checked" in node.attrs else "\u2610 "
            return ""
        if tag == "pre":
            return _code_block(node)
        if tag == "table":
            return self.table(node)
        if tag == "details":
            return self.details(node)
        if tag == "dt":
            return f"<p><strong>{_anchor(node)}{self.all(node.children)}</strong></p>"
        if tag in KEPT:
            if tag in ("br", "hr"):
                return f"<{tag} />"
            inner = self.blocks(node.children) if tag == "blockquote" else self.all(node.children)
            if tag == "p" and not inner.strip():
                return ""
            attrs = "".join(
                f' {name}="{int(value)}"' for name in ("colspan", "rowspan", "start")
                if (value := node.attrs.get(name, "")).isdecimal()
            )
            anchor = _anchor(node) if tag not in ("ul", "ol", "tr", "blockquote") else ""
            return f"<{tag}{attrs}>{anchor}{inner}</{tag}>"
        if tag in BLOCKS:
            return self.blocks(node.children)
        return _anchor(node) + self.all(node.children)  # span, mark, abbr...

    def link(self, node):
        inner = self.all(node.children)
        anchor = _anchor(node)
        if "href" not in node.attrs:
            return anchor + inner
        target = self.resolve(node.attrs["href"])
        if target is None:
            self.unlinked |= node.attrs["href"].strip() not in ("", "#")
            return anchor + inner
        if target[0] == "url":
            return f'{anchor}<a href="{_attr(target[1])}">{inner}</a>'
        if "<ac:image" in inner:  # not allowed in a link to a page
            return anchor + inner
        _, title, fragment = target
        place = f' ac:anchor="{_attr(fragment)}"' if fragment else ""
        page = f'<ri:page ri:content-title="{_attr(title)}" />' if title is not None else ""
        return f"{anchor}<ac:link{place}>{page}<ac:link-body>{inner}</ac:link-body></ac:link>"

    def image(self, node):
        alt = node.attrs.get("alt", "")
        src = node.attrs.get("src", "")
        target = self.resolve(src) if src else None
        if target is None or target[0] == "page":
            if src.lower().startswith("data:"):
                self.lost.add("an image that is inside the page itself")
            else:
                self.unlinked |= bool(src)
            return _text(alt)
        attrs = f' ac:alt="{_attr(alt)}"' if alt else ""
        for name in ("width", "height"):
            if node.attrs.get(name, "").isdecimal():
                attrs += f' ac:{name}="{node.attrs[name]}"'
        return f'<ac:image{attrs}><ri:url ri:value="{_attr(target[1])}" /></ac:image>'

    def table(self, node):
        rows, caption = [], ""

        def collect(parent):
            nonlocal caption
            for child in parent.children:
                if isinstance(child, str):
                    continue
                if child.tag == "tr":
                    rows.append(self.one(child))
                elif child.tag == "caption":
                    caption = self.blocks(child.children)
                else:
                    collect(child)

        collect(node)
        return f"{caption}<table><tbody>{''.join(rows)}</tbody></table>" if rows else caption

    def details(self, node):
        summary = next((c for c in node.children if isinstance(c, _Element) and c.tag == "summary"), None)
        title = " ".join(summary.text().split()) if summary else ""
        body = self.blocks([child for child in node.children if child is not summary])
        return _macro("expand", {"title": title} if title else {}, f"<ac:rich-text-body>{body}</ac:rich-text-body>")


def _has_block(node):
    if isinstance(node, str):
        return False
    return node.tag in BLOCKS or node.tag == TOC_MARKER or any(map(_has_block, node.children))


def _anchor(node):
    """Something for links to lead to, if the element has an id."""
    name = node.attrs.get("id") or (node.attrs.get("name") if node.tag == "a" else "")
    return _macro("anchor", {"": name}) if name else ""


def _code_block(node):
    code = next((c for c in node.children if isinstance(c, _Element) and c.tag == "code"), None)
    names = [name for element in (code, node) if element for name in element.attrs.get("class", "").split()]
    language = next((name.split("-", 1)[1] for name in names if name.startswith(("language-", "lang-"))), "")
    language = LANGUAGES.get(language.lower())
    text = _NOT_XML.sub("", node.text()).strip("\n").replace("]]>", "]]]]><![CDATA[>")
    return _macro(
        "code", {"language": language} if language else {},
        f"<ac:plain-text-body><![CDATA[{text}]]></ac:plain-text-body>",
    )


def _macro(name, parameters=None, body=""):
    inner = "".join(
        f'<ac:parameter ac:name="{key}">{_text(value)}</ac:parameter>' for key, value in (parameters or {}).items()
    )
    return f'<ac:structured-macro ac:name="{name}">{inner}{body}</ac:structured-macro>'


def _text(value):
    return escape(_NOT_XML.sub("", value), quote=False)


def _attr(value):
    return escape(_NOT_XML.sub("", value))
