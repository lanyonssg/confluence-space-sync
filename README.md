# confluence-space-sync

Keeps a [Lanyon](https://github.com/lanyonssg/lanyon) collection in sync with a
space in Confluence Cloud.

Each time the site is built, the collection's pages are sent to the space. Pages
that exist are updated in place, new ones are created, and ones that are gone
from Lanyon are moved to the trash. It only goes one way: Lanyon never reads
content back from Confluence.

## Setup

In `_config.yml`:

```yaml
url: https://docs.example.com   # your site, for links and images

collections:
  docs:

plugins:
  - https://github.com/lanyonssg/confluence-space-sync.git

confluence-space-sync:
  url: https://example.atlassian.net/wiki
  spaces:
    DOCS: docs                  # space key: collection
```

Add a line to `spaces` for each other space and its collection.

The sync only runs when these environment variables are set, so a build on your
own machine doesn't change Confluence unless you want it to:

- `CONFLUENCE_EMAIL`: the email address of an Atlassian account that can add,
  edit and delete pages in the space.
- `CONFLUENCE_API_TOKEN`: an
  [API token](https://id.atlassian.com/manage-profile/security/api-tokens) of
  that account. Don't put it in `_config.yml`.

A token with scopes needs `read:space:confluence`, `read:page:confluence`,
`write:page:confluence`, `delete:page:confluence`,
`read:content.property:confluence` and `write:content.property:confluence`. Its
`url` is `https://api.atlassian.com/ex/confluence/<cloud id>/wiki`, and
`https://example.atlassian.net/_edge/tenant_info` shows the cloud id.

It needs a version of Lanyon with the `before_layout` hook.

### Try it first

Set `CONFLUENCE_DRY_RUN=1` too, and the build prints what it would create,
update and remove without changing anything.

## Which pages are changed

Pages are matched by their source file. That is remembered in Confluence, so a
page can get a new title and keep its comments and history. A page that isn't
matched that way is matched by its title. This means that **a page someone wrote
in Confluence is taken over if a Lanyon page has the same title**. Its old
text stays in the page's history.

- **Edits made in Confluence** to a synced page are replaced in the next sync.
  They stay in the page's history too.
- **Only pages that Lanyon has synced are removed.** Other pages in the space
  are left alone. Removed pages go to the space's trash, where they can be
  restored from.
- **If a collection is empty**, nothing is removed, in case that is a mistake.
- **Two pages with the same title** can't be in one Confluence space, so the
  second is left out, with a warning.
- **One space belongs to one site.** Two sites with collections of the same name
  would remove each other's pages from it.

Pages are nested like their folders: `docs/setup/linux.md` goes under
`docs/setup/index.md`, if there is one, or else the closest `index` above it.

## What is sent

The plugin takes each page after everything in it is filled in and before the
site's layout goes around it. `{% include %}`, `_data/` and every other plugin's
changes to the content have been applied by then, in whatever order they ran.

Confluence's API doesn't accept Markdown. The page's HTML is converted to
Confluence's own format instead, so this works for any type of page:

| On the site | In Confluence |
| --- | --- |
| Links to pages in the collection | Links to the Confluence pages, headings included |
| Links to the rest of the site | Links to the site |
| Images | Images, loaded from the site |
| Code blocks | Code blocks, with their language |
| `{{ table_of_contents }}` | The table of contents macro |
| `<details>` | The expand macro |
| Task lists | ☐ and ☑ |

Images aren't uploaded, so readers need to be able to reach your site to see
them. Without `url`, images and links to the rest of the site are left out.
Embedded frames, videos and inline SVG are left out, with a warning.

With `-I`, only pages that are rendered again are sent. If a page couldn't be
sent, build without `-I` to try it again. A failed sync prints a warning, but
doesn't make the build fail.

Confluence Data Center has a different API, and isn't supported.

## Tests

The tests build sites with Lanyon and sync them to a stand-in for Confluence:

```
PYTHONPATH=../lanyon/src python3 -m unittest discover tests
```
