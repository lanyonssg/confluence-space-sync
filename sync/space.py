"""Makes one Confluence space the same as one collection.

What Confluence returns for a page is never quite what was sent, because it
rewrites the markup when it saves it. So pages aren't compared by their text.
Each page gets a content property that records what was last sent and the
version that made. A page is up to date if both are still the same.

That property is also what marks a page as Lanyon's. Pages without it were
written in Confluence, and are never removed.
"""
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from .client import ConfluenceError
from .storage import to_storage

PROPERTY = "lanyon"
READERS = 8  # threads


def sync_space(client, key, collection, pages, content, make_links):
    """pages is all of the collection's, and content has those that were rendered in this build."""
    space = client.space(key)
    home = space.get("homepageId")
    remote = {page["id"]: page for page in client.pages(space["id"])}
    with ThreadPoolExecutor(READERS) as pool:
        properties = dict(zip(remote, pool.map(lambda id_: client.property(id_, PROPERTY), remote)))
    states = {id_: state for id_, found in properties.items() if (state := _state(found, id_))}

    sources = {str(page["path"]) for page in pages}
    pages = _unique_titles(sorted(pages, key=_parents_first))
    links = make_links(pages)
    ids = _match(pages, remote, states)
    folders = {PurePosixPath(str(p["path"])).parent: str(p["path"]) for p in pages if _is_index(p)}
    counts = dict.fromkeys(("created", "updated", "unchanged", "removed", "failed"), 0)
    say = "would be " if client.dry_run else ""

    for page in pages:
        source, title = str(page["path"]), str(page["title"])
        id_ = ids.get(source)
        if source not in content:  # an incremental build, and the page hasn't changed
            if id_ is None:
                print(f"WARNING: confluence: {source} isn't in Confluence yet. Build without -I to send every page")
            else:
                counts["unchanged"] += 1
            continue
        html, path = content[source]
        body = to_storage(html, lambda href: links.resolve(href, page, path), source)
        sent = hashlib.sha256(f"{title}\0{body}".encode("utf-8", "surrogatepass")).hexdigest()
        parent_source = _parent(source, folders)
        parent = ids.get(parent_source) or home
        if parent == id_:
            parent = None

        old, state = remote.get(id_), states.get(id_, {})
        if old and (
            state.get("sent") == sent and state.get("version") == _version(old) and state.get("source") == source
            and old["title"] == title and (parent is None or old.get("parentId") == parent)
        ):
            counts["unchanged"] += 1
            continue

        action = "updated" if old else "created"
        note = ""
        if old and not state:
            note = " (it was already in Confluence, and is now kept in sync)"
        elif old and state.get("version") != _version(old):
            note = " (this replaces changes made in Confluence)"
        try:
            if client.dry_run:
                ids[source] = id_ or f"new page {source}"
            elif old:
                result = client.update_page(id_, title, body, parent, _version(old) + 1)
            else:
                result = client.create_page(space["id"], title, body, parent)
                ids[source] = id_ = result["id"]
                # Or it opens in Confluence's old editor.
                client.set_property(id_, "editor", "v2")
            if not client.dry_run:
                client.set_property(id_, PROPERTY, {
                    "source": source, "collection": collection, "page": id_,
                    "sent": sent, "version": _version(result),
                }, properties.get(id_))
        except ConfluenceError as exc:
            print(f"WARNING: confluence: {source} ({title}) could not be {action}: {exc}")
            counts["failed"] += 1
            continue
        print(f"confluence: {title} {say}{action}{note}")
        counts[action] += 1

    # Last, once the pages that stay have been moved out from under them.
    stale = [
        id_ for id_, state in states.items()
        if state.get("collection") == collection and state.get("source") not in sources
        and id_ not in ids.values() and id_ != home
    ]
    if stale and not sources:
        print(f"WARNING: confluence: {collection} has no pages, so none were removed from {key}, in case that is a mistake")
        stale = []
    for id_ in stale:
        title = remote[id_]["title"]
        try:
            if not client.dry_run:
                client.trash_page(id_)
        except ConfluenceError as exc:
            print(f"WARNING: confluence: {title} could not be removed: {exc}")
            counts["failed"] += 1
            continue
        print(f"confluence: {title} {say}moved to the trash, because {states[id_]['source']} is gone")
        counts["removed"] += 1

    summary = ", ".join(f"{n} {name}" for name, n in counts.items() if n or name != "failed")
    print(f"confluence: {collection} to {key}{' (dry run)' if client.dry_run else ''}: {summary}")


def _version(page):
    return page["version"]["number"]


def _state(found, page_id):
    """What the last sync recorded on a page, or None if it isn't Lanyon's."""
    value = found.get("value") if found else None
    # Copying a page in Confluence copies its properties. The copy isn't Lanyon's.
    return value if isinstance(value, dict) and value.get("page") == page_id and value.get("source") else None


def _is_index(page):
    return PurePosixPath(str(page["path"])).stem == "index"


def _parents_first(page):
    return len(PurePosixPath(str(page["path"])).parts), not _is_index(page), str(page["path"])


def _parent(source, folders):
    """The source of the page to put a page under: the index of its folder, or else of the closest one above."""
    for folder in PurePosixPath(source).parents:
        if folders.get(folder, source) != source:
            return folders[folder]
    return None


def _unique_titles(pages):
    """Confluence can't have two pages with the same title in a space."""
    used, unique = {}, []
    for page in pages:
        title = str(page["title"]).casefold()
        if title in used:
            print(f"WARNING: confluence: {page['path']} isn't synced, because it has the same title as {used[title]}")
            continue
        used[title] = page["path"]
        unique.append(page)
    return unique


def _match(pages, remote, states):
    """{source: page id} of the pages that are already in Confluence.

    First by source file, so that a page can get a new title. Then by title,
    for a source file that was renamed or a page that was written by hand.
    """
    by_source = {state["source"]: id_ for id_, state in states.items()}
    ids = {source: by_source[source] for page in pages if (source := str(page["path"])) in by_source}
    taken = set(ids.values())
    by_title = {page["title"].casefold(): id_ for id_, page in remote.items() if id_ not in taken}
    for page in pages:
        if (source := str(page["path"])) not in ids and (id_ := by_title.get(str(page["title"]).casefold())):
            ids[source] = id_
    return ids
