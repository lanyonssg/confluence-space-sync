"""The parts of Confluence Cloud's REST API (v2) that the sync needs."""
import base64
import http.client
import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, quote, urlencode, urlsplit

TIMEOUT = 30  # seconds
ATTEMPTS = 5
MAX_WAIT = 60  # seconds
PAGE_SIZE = 250  # the most that Confluence allows


class ConfluenceError(Exception):
    pass


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """urllib would send the API token along to wherever a redirect goes."""

    def redirect_request(self, *args):
        return None


class Client:
    def __init__(self, url, email, token, dry_run=False):
        self.api = f"{url}/api/v2"
        self.dry_run = dry_run
        self._headers = {
            "Authorization": "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode(),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        self._opener = urllib.request.build_opener(_NoRedirects)

    def space(self, key):
        for space in self._list("/spaces", keys=key):
            if space.get("key") == key:
                return space
        raise ConfluenceError(f"there is no space with the key {key}, or this account can't see it")

    def pages(self, space_id):
        """Every published page in a space, without its body."""
        return list(self._list(f"/spaces/{space_id}/pages", status="current"))

    def create_page(self, space_id, title, body, parent_id):
        page = {"spaceId": space_id, "status": "current", "title": title, "body": _storage(body)}
        if parent_id:
            page["parentId"] = parent_id
        return self._request("POST", "/pages", page)[0]

    def update_page(self, page_id, title, body, parent_id, version):
        page = {
            "id": page_id, "status": "current", "title": title, "body": _storage(body),
            "version": {"number": version, "message": "Synced from Lanyon"},
        }
        if parent_id:
            page["parentId"] = parent_id
        return self._request("PUT", f"/pages/{page_id}", page)[0]

    def trash_page(self, page_id):
        """Move a page to the trash, where it can be restored from."""
        self._request("DELETE", f"/pages/{page_id}")

    def property(self, page_id, key):
        return next((p for p in self._list(f"/pages/{page_id}/properties", key=key) if p.get("key") == key), None)

    def set_property(self, page_id, key, value, current=None):
        """current is the property as it is now, or None if the page doesn't have it."""
        data = {"key": key, "value": value}
        if current is None:
            self._request("POST", f"/pages/{page_id}/properties", data)
        else:
            data["version"] = {"number": current["version"]["number"] + 1}
            self._request("PUT", f"/pages/{page_id}/properties/{current['id']}", data)

    def _list(self, path, **query):
        query["limit"] = PAGE_SIZE
        while True:
            data, headers = self._request("GET", f"{path}?{urlencode(query)}")
            yield from data["results"]
            link = (data.get("_links") or {}).get("next")
            if not link:
                match = re.search(r'<([^>]*)>\s*;\s*rel="?next"?', headers.get("Link") or "")
                link = match[1] if match else None
            # Only the cursor: the rest isn't always right for scoped tokens.
            cursor = parse_qs(urlsplit(link).query).get("cursor") if link else None
            if not cursor:
                return
            query["cursor"] = cursor[0]

    def _request(self, method, path, data=None):
        """(JSON response, headers)"""
        if self.dry_run and method != "GET":
            raise AssertionError("a dry run must not change anything")
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.api + quote(path, safe="/?&=%+"), body, self._headers, method=method)
        for attempt in range(1, ATTEMPTS + 1):
            try:
                with self._opener.open(request, timeout=TIMEOUT) as response:
                    text = response.read()
                    return (json.loads(text) if text else {}), response.headers
            except urllib.error.HTTPError as exc:
                # A server error may come after the change was made, so only reading is safe to repeat.
                again = exc.code == 429 or (exc.code >= 500 and method == "GET")
                if not again or attempt == ATTEMPTS:
                    raise ConfluenceError(_explain(exc)) from exc
                wait = exc.headers.get("Retry-After") or ""
                time.sleep(min(int(wait) if wait.isdigit() else 2 ** attempt, MAX_WAIT))
            except (OSError, http.client.HTTPException, ValueError) as exc:
                raise ConfluenceError(f"no usable answer from {self.api}: {exc}") from exc


def _storage(body):
    return {"representation": "storage", "value": body}


def _explain(exc):
    if exc.code == 401:
        return "Confluence didn't accept the email address and API token (401)"
    if 300 <= exc.code < 400:
        return f"Confluence redirected to {exc.headers.get('Location')} ({exc.code}), so check the url setting"
    detail = ""
    try:
        data = json.loads(exc.read())
        errors = data.get("errors") or [data]
        detail = ": " + "; ".join(
            " ".join(str(e[k]) for k in ("title", "detail", "message") if e.get(k)) for e in errors
        )
    except (ValueError, AttributeError, OSError, TypeError):
        pass
    return f"Confluence answered {exc.code} {exc.reason}{detail}"
