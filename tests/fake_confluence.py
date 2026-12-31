"""A stand-in for Confluence Cloud, with the parts of its REST API that the plugin uses.

It is strict about what Confluence is strict about: versions, unique titles,
well-formed markup, and trashing before anything else.
"""
import json
import re
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PAGE_SIZE = 2  # small, so that the tests need several requests for a list
AUTH = "Basic bWVAZXhhbXBsZS5jb206c2VjcmV0"  # me@example.com:secret


class Refused(Exception):
    pass


class FakeConfluence:
    def __init__(self):
        self.pages = {}
        self.trash = {}
        self.properties = {}  # {page id: {key: property}}
        self.writes = []
        self.busy = 0  # how many requests to turn away first
        self.next_id = 100
        self.home = self.add("Space Home", None)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(length)) if length else None
                headers = {}
                if self.headers["Authorization"] != AUTH:
                    status, answer = 401, {}
                elif fake.busy:
                    fake.busy -= 1
                    status, answer, headers = 429, {}, {"Retry-After": "0"}
                else:
                    try:
                        status, answer = fake.answer(self.command, self.path, data)
                    except Refused as exc:
                        status, answer = 400, {"errors": [{"title": str(exc)}]}
                body = b"" if answer is None else json.dumps(answer).encode()
                self.send_response(status)
                for name, value in {**headers, "Content-Length": str(len(body))}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_DELETE = handle_any

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/wiki"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def add(self, title, parent, body="<p>by hand</p>"):
        id_ = str(self.next_id)
        self.next_id += 1
        self.pages[id_] = {
            "id": id_, "title": title, "parentId": parent, "version": {"number": 1}, "body": body, "status": "current",
        }
        self.properties[id_] = {}
        return id_

    def edit(self, id_, body):
        self.pages[id_]["body"] = body
        self.pages[id_]["version"]["number"] += 1

    def find(self, title):
        return next((page for page in self.pages.values() if page["title"] == title), None)

    def answer(self, method, url, data):
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        path = parts.path.removeprefix("/wiki/api/v2")
        if method != "GET":
            self.writes.append((method, path, data))
        if path == "/spaces":
            spaces = [{"id": "7", "key": "DOCS", "homepageId": self.home}]
            return 200, {"results": [s for s in spaces if s["key"] in query["keys"]], "_links": {}}
        if path == "/spaces/7/pages":
            start = int(query.get("cursor", ["0"])[0])
            pages = [{k: v for k, v in p.items() if k != "body"} for p in self.pages.values()]
            links = {}
            if start + PAGE_SIZE < len(pages):
                links["next"] = f"/wiki/api/v2/spaces/7/pages?limit=1&cursor={start + PAGE_SIZE}"
            return 200, {"results": pages[start:start + PAGE_SIZE], "_links": links}
        if path == "/pages" and method == "POST":
            self.check(data)
            id_ = self.add(data["title"], data.get("parentId", self.home), data["body"]["value"])
            return 200, self.pages[id_]
        if match := re.fullmatch(r"/pages/(\d+)", path):
            page = self.pages[match[1]]
            if method == "DELETE":
                self.trash[match[1]] = self.pages.pop(match[1])
                for child in self.pages.values():
                    if child["parentId"] == match[1]:
                        child["parentId"] = page["parentId"]
                return 204, None
            self.check(data, page)
            page.update(title=data["title"], parentId=data.get("parentId", page["parentId"]), body=data["body"]["value"])
            page["version"] = {"number": data["version"]["number"]}
            return 200, page
        if match := re.fullmatch(r"/pages/(\d+)/properties(?:/(\w+))?", path):
            properties = self.properties[match[1]]
            if method == "GET":
                return 200, {"results": [p for k, p in properties.items() if k in query["key"]], "_links": {}}
            if method == "POST":
                if data["key"] in properties:
                    raise Refused("the property already exists")
                properties[data["key"]] = {"id": f"p{data['key']}", "version": {"number": 1}, **data}
            else:
                old = properties[data["key"]]
                if old["id"] != match[2] or data["version"]["number"] != old["version"]["number"] + 1:
                    raise Refused("wrong property version")
                properties[data["key"]] = {"id": old["id"], **data}
            return 200, properties[data["key"]]
        return 404, {}

    def check(self, data, page=None):
        if page and data["version"]["number"] != page["version"]["number"] + 1:
            raise Refused("wrong version")
        same = self.find(data["title"])
        if same and same is not page:
            raise Refused("A page with this title already exists")
        parent = data.get("parentId")
        while parent:
            if parent not in self.pages or (page and parent == page["id"]):
                raise Refused("bad parent")
            parent = self.pages[parent]["parentId"]
        parse_storage(data["body"]["value"])


def parse_storage(body):
    try:
        return ET.fromstring(f'<x xmlns:ac="ac" xmlns:ri="ri">{body}</x>')
    except ET.ParseError as exc:
        raise Refused(f"Error parsing xhtml: {exc}") from exc
