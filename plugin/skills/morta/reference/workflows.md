# Morta recipes

Worked examples for the jobs people ask for most. `<hub_id>`, `<table_id>`, `<view_id>`, `<document_id>` and
`<row_id>` stand for IDs. A link copied from the browser works in place of a Hub, Table, View or Document ID,
not a row's. Run any write with `--dry-run` first, as SKILL.md says.

## Find what a link points to

```bash
morta open 'https://app.morta.io/hub/<hub_id>/table/<table_id>/view/<view_id>'
```

It prints `kind` (`hub`, `document`, `table` or `view`), `name`, `url` and the IDs in the link (`hub_id`,
`document_id`, `table_id`, `view_id`). Then, by kind:

- a Hub: list what's in it (next recipe)
- a Document: `morta document retrieve <document_id>`
- a View: `morta table views rows list <view_id> --limit 20` to see its first rows

A link from `app.ca.morta.io` needs a profile signed in to the ca site; see Regions in SKILL.md.

## List Hubs, and a Hub's Tables, Documents and Views

```bash
morta user hubs list --fields name,publicId
morta hub get-tables <hub_id> --fields name,publicId
morta hub get-documents <hub_id> --fields name,publicId
morta hub search-resources <hub_id> --search 'snagging'
morta table views list <table_id> --fields name,publicId,isDefault
morta table list-columns <table_id> --fields name,kind,publicId
```

When the user names a Table or Document but gives no link, find it by name in the Hub's list (or with
`search-resources`), and if several match, ask which one they mean.

## Read the rows of a View, filtered and sorted

```bash
morta table views rows list <view_id> \
  --filter '{"columnName": "Status", "filterType": "eq", "value": "Open"}' \
  --sort 'Due date:asc' --limit 200 --fields publicId,rowData
```

- The View's own filters apply first; `--filter` narrows its rows further.
- `filterType` is one of `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `contains`, `not_contains`, `starts_with`,
  `ends_with`, `is_null` and `is_not_null` (give `"value": null` with these two), or `one_of` and `not_one_of`,
  which take `"multipleValues": ["Open", "On hold"]` instead of `value`.
- `--filter` takes one condition and `--sort` one column (`Column name:asc` or `:desc`); given twice, the last
  one wins. For more conditions, read the rows and filter them yourself, export the View (below), or use the
  MCP server's `get_rows` tool, which takes a list of conditions.
- Column names are spelled as in Morta. A wrong name or a filter its column can't run exits 8.
- `morta table row get-rows <table_id>` reads the whole Table instead, with no View's filters (Table Owners
  only); it takes the same `--filter` and `--sort`.

## Add rows from a CSV file

The first line of the file names the columns; each must match a column of the Table (case doesn't matter).
Empty cells are left out, so the row gets the column's default.

```bash
morta import <table_id> snags.csv --dry-run
morta import <table_id> snags.csv
```

The dry run reads the Table's columns, checks every row and shows the first request; nothing is written.
The result is `{"created", "updated", "failed", "errors"}`. For a View's ID add `--view` (a View link needs
nothing extra); people who only have a View must import through it.

## Upsert rows on a key column

Update the rows whose key matches and add the rest. The key column should hold a unique value per row, such
as a reference number.

```bash
morta import <table_id> snags.csv --upsert-on 'Ref' --dry-run
morta import <table_id> snags.csv --upsert-on 'Ref'
```

An empty cell is left out, so it leaves that cell of a matched row as it is; a CSV can't clear a cell. To clear
one, send JSON with `null` for it, as below.

For a few rows without a file, send JSON:

```bash
morta table views rows upsert <view_id> --upsert-column-name 'Ref' \
  --data '{"rows": [{"rowData": {"Ref": "SN-014", "Status": "Closed", "Due": null}}]}' --dry-run
```

`morta table row upsert <table_id>` takes the same flags for a Table. Up to 2,500 rows per request.

## Update particular rows

Find the rows' `publicId` first (by reading them with a filter), then send only the cells that change:

```bash
morta table views rows update <view_id> \
  --data '{"rows": [{"publicId": "<row_id>", "rowData": {"Status": "Closed"}}]}' --dry-run
```

## Delete rows

Only when the user asked for these rows to go. Read them first and say which and how many will be deleted.

```bash
morta table views rows delete <view_id> --data '{"rowIds": ["<row_id>", "<row_id>"]}' --dry-run
morta table views rows delete <view_id> --data '{"rowIds": ["<row_id>", "<row_id>"]}' --yes
```

`morta table delete-rows <table_id>` does the same on a Table. `morta table truncate` empties a whole Table:
never use it to delete some rows.

## Create a Hub, a Table with columns, and a View

```bash
morta hub create --name 'Riverside Phase 2'
morta table create --project-id <hub_id> --name 'Snags' \
  --data '{"columns": [{"name": "Ref", "kind": "text"}, {"name": "Status", "kind": "select", "kindOptions": {"manualOptions": ["Open", "Closed"]}}, {"name": "Due date", "kind": "date"}]}'
morta table column create <table_id> --name 'Raised by' --kind text
morta table views create <table_id> --name 'Open snags' --include-all-columns \
  --data '{"filterSettings": [{"columnName": "Status", "filterType": "eq", "value": "Open"}], "sortSettings": [{"columnName": "Due date", "direction": "asc"}]}'
```

- Each command prints what it made; take the new `publicId` from it for the next step.
- `--project-id` is the Hub's ID (the API's old name for a Hub).
- `morta describe table create` lists every column setting (`kindOptions`, `formula`, `defaultValue`, ...).
- A select column's choices go in `kindOptions.manualOptions`.

## Export a Table or View

```bash
morta export <table_id> --format csv --out snags.csv
morta export 'https://app.morta.io/hub/<hub_id>/table/<table_id>/view/<view_id>' --format json --out open.json
morta export <view_id> --view --columns 'Ref,Status' --format csv --out refs.csv
```

- A View's export has its filters and columns; a Table's has every row and column.
- Without `--out`, the rows go to stdout. `--out` replaces an existing file.
- Export is for whole Tables: it pages through everything, with no 1,000-row cap.
- In a CSV, text starting with `=`, `+`, `-` or `@` gets a `'` in front, so a spreadsheet shows it rather than running it as a formula. `morta import` takes the `'` off again; read the cell without it when you use the file yourself. JSON is written as it is.
