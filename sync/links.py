"""Works out what a link in a page leads to."""
import posixpath
import re
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit

HTML_SUFFIXES = ("", ".html", ".htm", ".xhtml")
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:|//", re.IGNORECASE)


def is_html_page(page):
    """Whether Lanyon writes a page as HTML, and not as a stylesheet or a feed."""
    url = str(page.get("url", ""))
    suffix = PurePosixPath(url).suffix.lower()
    # In "/v1.2/" and "/v1.2", the ".2" isn't an extension.
    return url.endswith("/") or suffix in HTML_SUFFIXES or not re.fullmatch(r"\.[a-z]\w*", suffix)


class Links:
    def __init__(self, site, synced):
        """synced is the pages that are in the Confluence space."""
        self.root = str(site.get("url") or "").rstrip("/")
        self.baseurl = "/" + str(site.get("baseurl") or "").strip("/")
        self.titles = {str(page["path"]): str(page["title"]) for page in synced}
        self.pages = {}
        pages = site.get("all_pages", [])
        for page in pages:
            self.pages.setdefault(unquote(str(page["url"])).strip("/"), page)
        for page in pages:
            path = PurePosixPath(str(page["path"]))
            if path.stem == "index":
                self.pages.setdefault("" if len(path.parts) == 1 else str(path.parent), page)
            for name in (str(path), str(path.with_suffix("")), str(path.with_suffix(".html"))):
                self.pages.setdefault(name, page)

    def resolve(self, href, page, source):
        """What href leads to, in a page whose source file is source.

        ("page", title, anchor) for a page in the same space, with title None
        for the page itself; ("url", address) for anything else; or None if
        it is only on the site, and the site's address isn't known.
        """
        href = href.strip()
        if href.startswith("#"):
            return ("page", None, unquote(href[1:])) if len(href) > 1 else None
        if self.root and (href + "/").startswith(self.root + "/"):
            href = href[len(self.root):] or "/"
        elif _SCHEME.match(href):
            scheme = href.split(":", 1)[0].lower()
            return None if scheme in ("javascript", "vbscript", "data") else ("url", href)

        parts = urlsplit(href)
        path = unquote(parts.path)
        if path.startswith("/"):
            if self.baseurl != "/" and (path + "/").startswith(self.baseurl + "/"):
                path = path[len(self.baseurl):]
            candidates = [path.lstrip("/")]
        else:
            # Links can be relative to the source file or to the page's address.
            candidates = [
                posixpath.join(posixpath.dirname(str(page["path"])), path),
                posixpath.join(posixpath.dirname(unquote(str(page["url"])).lstrip("/")), path),
            ]
        candidates = [_normal(candidate) for candidate in candidates]

        for candidate in candidates:
            target = self.pages.get(candidate)
            if target is None:
                continue
            title = self.titles.get(str(target["path"]))
            if title is not None:
                own = target["path"] == page["path"]
                return ("page", None if own and parts.fragment else title, unquote(parts.fragment))
            return self._on_site(str(target["url"]), parts)
        found = candidates[0]
        if len(candidates) > 1:
            top = source.parents[len(PurePosixPath(str(page["path"])).parts) - 1]
            found = next((c for c in candidates if (top / c).is_file()), found)
        return self._on_site("/" + quote(found) + ("/" if found and path.endswith("/") else ""), parts)

    def _on_site(self, path, parts):
        if not self.root:
            return None
        query = f"?{parts.query}" if parts.query else ""
        fragment = f"#{parts.fragment}" if parts.fragment else ""
        return "url", f"{self.root}{self.baseurl.rstrip('/')}{path}{query}{fragment}"


def _normal(path):
    """Without any ".." or slashes around it; "" is the site's home page."""
    return posixpath.normpath("/" + path).strip("/")
