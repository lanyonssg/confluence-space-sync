"""Lanyon plugin: keep a Confluence space the same as a collection.

before_layout collects each page's finished content as Lanyon renders it, and
after_build sends it to Confluence once the site is written. See README.md.
"""
import os

from .sync.client import Client, ConfluenceError
from .sync.config import load_settings
from .sync.links import Links, is_html_page
from .sync.space import sync_space

EMAIL, TOKEN, DRY_RUN = "CONFLUENCE_EMAIL", "CONFLUENCE_API_TOKEN", "CONFLUENCE_DRY_RUN"

_content = {}  # {page path: (its content as HTML, its source file)}


def before_build(site):
    _content.clear()


def before_layout(site, page, content, path):
    if is_html_page(page):
        _content[str(page["path"])] = (content, path)


def after_build(site, out_root):
    settings = load_settings(site)
    if settings is None:
        return
    email, token = os.environ.get(EMAIL), os.environ.get(TOKEN)
    if not email or not token:
        print(f"confluence: not syncing, because {EMAIL} and {TOKEN} aren't both set")
        return
    if not _content:
        if not _has_hook():
            print("WARNING: confluence: this version of Lanyon is too old, as it has no before_layout hook")
        else:
            print("confluence: no pages were rendered, so there is nothing to sync")
        return

    dry_run = os.environ.get(DRY_RUN, "").lower() not in ("", "0", "false", "no")
    client = Client(settings.url, email, token, dry_run)
    for key, collection in settings.spaces.items():
        try:
            pages = [page for page in site[collection] if is_html_page(page)]
            sync_space(client, key, collection, pages, _content, lambda synced: Links(site, synced))
        except ConfluenceError as exc:
            print(f"WARNING: confluence: could not sync {collection} to space {key}: {exc}")


def _has_hook():
    from lanyon import plugins
    return hasattr(plugins, "run_before_layout")
