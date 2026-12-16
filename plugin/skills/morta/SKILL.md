---
name: morta
description: Read and change data in Morta (morta.io), the construction data platform, through the morta command line. Use when the user mentions Morta or a Morta Hub, Table, View, Document, column or row, pastes an app.morta.io or app.ca.morta.io link, or wants to list, read, filter, export, import, add, update or delete Morta rows, or create Hubs, Tables, columns or Views.
---

# Working with Morta through the `morta` command line

Every Morta action is a `morta` command. When you run it, its output is captured rather than shown on a
terminal, so it prints JSON on stdout and nothing else there: parse it, don't scrape it.

## Before you start

1. Run `morta whoami`. It prints the account and region the saved key belongs to.
2. Exit code 5 means nobody is signed in. Ask the user to run `morta login` in their own terminal (it asks
   for a personal API key from their Morta profile, under Integrations). Never ask them to paste a key into
   the chat, and never put one on a command line.
3. If `morta` isn't installed, ask the user to install it (`pipx install morta-cli`).

## How Morta is organised

- **Hub**: a workspace holding Documents and Tables, with its own members. Hub roles are Owner, Builder
  and Member.
- **Table**: rows and typed columns, like a small database. A row is `{"publicId": ..., "rowData": {...}}`,
  where `rowData` maps **column names** to values.
- **View**: a saved way of showing one Table: its filters, sorts, hidden columns, grouping and colours. A
  Table always has a default View and can have many more (spreadsheet, form, chart, calendar, matrix,
  transpose, custom). Reading rows through a View applies its filters and shows only its columns.
- **Document**: pages of sections with text and embedded Views of Tables.
- **Column**: a name, a kind (`text`, `integer`, `float`, `percentage`, `date`, `datetime`, `select`,
  `multiselect`, `checkbox`, `link`, `email`, `phone`, `attachment`, `duration`, `json`, ...) and an ID
  (`publicId`). Formula columns, lookups (columns filled from another Table) and synced columns (fed by an
  integration) can't be written.
- **Roles**: Owner is the only role on a Table. Other people are given a View, as Viewer (read) or
  Contributor (read and write rows). Someone who only has a View gets exit code 4 (forbidden) from
  Table-level commands, and must use the View's commands.
- **Legacy names**: the API still says `project` for Hub and `process` for Document in some flags and
  fields. `--project-id` takes a Hub ID; `processPublicId` is a Document ID.

## Links and IDs

IDs are UUIDs. Users usually paste links copied from the browser:

- `https://app.morta.io/hub/<hub_id>` (or its `/settings` or `/relationships` page)
- `https://app.morta.io/hub/<hub_id>/document/<document_id>`
- `https://app.morta.io/hub/<hub_id>/table/<table_id>` and `.../table/<table_id>/view/<view_id>`
- `https://app.morta.io/hub/<hub_id>/view/<view_id>`

Older links say `/project/` and `/process/`; they work too. A link to any other Morta page is refused with exit
code 2. Paste a link as an argument or flag wherever a command wants an ID (`--project-id` and other ID
flags included): the CLI takes the ID it needs from it (a `/table/.../view/...` link gives a table ID or a view
ID, whichever the command wants). Inside `--data` JSON a link works too, under a key that holds an ID
(`projectId`, `sourceTableId`, `viewIds`, at any depth); a link under any other key is sent as written.
To find out what a link is, and its IDs, run `morta open <link>`: it prints its kind, name and IDs.

## Regions

Morta runs two separate sites: **uk** (`app.morta.io`, the default) and **ca** (`app.ca.morta.io`). An API
key belongs to one site. When a link is from the other site, the command adds a note on stderr
(`That link is from the ca site; you're signed in to uk.`) and the IDs won't be found. Use a profile signed
in to that site, e.g. `morta whoami --profile ca`; if there is none, ask the user to run
`morta login --profile ca --region ca`.

## Finding the right command

There is a command for every operation of the public API (about 240). Don't guess names or flags:

```bash
morta commands --search 'add rows'          # ranked matches with an example of each
morta describe table views rows list        # arguments, options, request body schema, example
morta describe table views                  # what a group holds
```

Commands that send a body take `--data` with JSON: a string or `@file.json` (`-` reads stdin, which needs a
pipe; write a file instead). Flags for single fields of the body (such as `--name`) are merged over it.
A link under an ID key in `--data` becomes the ID, as with the flags. `body_schema` in `morta describe`
shows the fields; they are camelCase.

## Rules for running commands

1. **One `morta` command per Bash call**, on its own: no shell variables (`T=...`), `;`, `&&`, `|`, `>` or
   `$(...)`. You are usually allowed to run `morta` and nothing else, so anything around it is refused and the
   turn is wasted. Copy IDs from one command's output into the next command yourself. Instead of a pipe or a
   redirect, use `--fields` to trim, `-o csv` or `-o yaml` to change the format, and
   `morta export <table_id> --out rows.csv` to write a file.
2. **Trim output** with `--fields`, e.g. `morta user hubs list --fields name,publicId`. Dotted paths
   work (`--fields name,owner.name`). Progress and notes go to stderr as `{"note": "..."}` lines.
3. **Errors** are one JSON object on stderr: `{"error": {"code", "status", "message", "hint"}}`. Read the
   `hint`; it says what to do next. A refused request (exit 8) can also carry `errors`, the API's list of
   `{"attribute", "messages"}`, one for each field it refused. Exit codes:

   | Exit | Meaning |
   | --- | --- |
   | 0 | worked |
   | 1 | unexpected error |
   | 2 | usage: a wrong flag, argument or link, or a command refused without `--yes` |
   | 3 | not found (wrong ID, or a link from the other region) |
   | 4 | forbidden: the user lacks the role for this |
   | 5 | not signed in, or the key was rejected |
   | 6 | rate limited, even after retries |
   | 7 | Morta server error |
   | 8 | validation: the request was refused, e.g. a wrong column name or value |
   | 130 | interrupted |

4. **Paging.** Commands that list pages of results stop at 1,000 items. `--limit N` changes that and
   `--all` fetches everything. When the result was cut, a note on stderr says
   `Showing 1000 rows; use --all for everything.` If you got exactly the limit, assume there is more. For
   whole Tables use `morta export`. Lists that aren't paged (`"paged"` is absent in `morta describe`) come
   whole; they take `--all` too, and `--limit N` shows the first N.
5. **Dry run before writing.** Add `--dry-run` to any command that changes data first: it prints the exact
   request (method, URL, query, JSON body) and sends nothing. Check the IDs and column names in it. When the
   change is large or the user's wording was loose, show them what will change and ask before running it.
6. **Destructive commands** (delete, truncate, remove, revoke, permanently delete) refuse to run without
   `--yes` and exit 2 with `Refusing to run without confirmation`. Add `--yes` only when the user has asked
   for that deletion, naming what goes. Never add it just to get past the refusal. Delete by row ID, never by
   truncating a Table, unless truncating is what they asked for. Commands that create an API key, show a
   Hub's secrets (`morta hub secrets list`) or show its webhooks (`morta hub get-notifications`,
   `morta hub get-sent-notifications`, whose custom headers can hold credentials) are refused the same way:
   their output holds a secret, so add `--yes` only when the user asked to see it.
7. **Column names, not IDs, in row data.** `rowData`, `--filter`, `--sort`, import headers and upsert
   columns all use column names, spelled as in Morta. Commands that change a column itself
   (`morta table column update`) take the column's ID: get it from
   `morta table list-columns <table_id> --fields name,kind,publicId`.
8. **Table or View.** `morta table row get-rows` reads every row of a Table (Owners only).
   `morta table views rows list` reads through a View: its filters, sorting and columns apply. When the
   user gave a link to a View, or only has a View, read and write with the `table views rows` commands
   (`list`, `add`, `update`, `upsert`, `delete`).
9. **Bulk work**: `morta export` writes every row of a Table or View to CSV or JSON, and `morta import` adds or
   upserts the rows of a CSV in batches. Use them instead of a loop of single-row commands. One add, update
   or upsert request takes at most 2,500 rows.
10. **Several accounts**: `--profile NAME` picks a saved sign-in. `MORTA_API_KEY`, when set in the
   environment, is used instead of every saved key, whatever the profile.

## The MCP server

`morta mcp` runs Morta as an MCP server for Claude Desktop, Claude Code, Codex or any MCP client, signed in as
the CLI is. Its tools: `whoami`, `list_hubs`, `list_hub_resources`, `get_rows`, `add_or_update_rows`,
`open_url`, `find_command`, `describe_command` and `run_command` (any other command; it refuses destructive
ones, and those that create an API key or show a Hub's secrets or webhooks, until the user has agreed). `get_rows` and
`run_command` return 100 rows unless asked for more (at most 1,000), and say when there are more. `morta setup`
gives Claude Code and Codex this skill and the server, and Claude Desktop the server only. If these tools are available to you, they act for the same account as the CLI, so use
whichever is to hand; the rules above apply to both.

## Recipes

`reference/workflows.md` has worked examples. Read it for any of these:

- find what a link points to
- list a Hub's Tables and Documents
- read the rows of a View, filtered and sorted
- add rows from a CSV, or upsert them on a key column
- update or delete particular rows
- create a Hub, a Table with columns, and a View
- export a Table or View
- write select and multi-select values
- colour a View's rows
- set up a webhook
- find a template and make a Document or Hub from it
- send a request to a source system such as Procore (a passthrough), for example to create a placeholder there
