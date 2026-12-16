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
  --filter '{"columnName": "Cost", "filterType": "gt", "value": "1000"}' \
  --sort 'Due date:asc' --sort 'Cost:desc' --limit 200 --fields publicId,rowData
```

- The View's own filters apply first; `--filter` narrows its rows further.
- `filterType` is one of `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `contains`, `not_contains`, `starts_with`,
  `ends_with`, `is_null` and `is_not_null` (give `"value": null` with these two), or `one_of` and `not_one_of`,
  which take `"multipleValues": ["Open", "On hold"]` instead of `value`.
- Give `--filter` once per condition; a row must meet them all. To match either of two sets of conditions,
  give each condition an `"orGroup"` name: a row must meet every condition of at least one group.
- Give `--sort` once per column (`Column name:asc` or `:desc`), the first given sorting first.
- The MCP server's `get_rows` tool takes a list of conditions the same way.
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

## Write select and multi-select values

```bash
morta table list-columns <table_id> --fields name,kind,kindOptions
morta table row add <table_id> --data '{"rows": [{"rowData": {"Ref": "SN-201", "Status": "Open", "Trades": ["Electrical", "Plumbing"]}}]}'
```

- A select cell holds one option, spelled exactly as the option is: `"Status": "Open"`.
- A multi-select cell holds a list of options: `["Electrical", "Plumbing"]`, never one string joined with commas.
- Read the options before writing. A select with its own list has them in `kindOptions.manualOptions`. One
  that takes its options from another Table has none there: search them with
  `morta table views columns select-options retrieve-select-options <view_id> <column_id> --search '<text>'`.
- Write only values that are options. Another value is saved but shows as invalid in the grid. If the value
  the user wants isn't an option, ask them before adding it to the column's options.

## Colour a View's rows

```bash
morta table views retrieve <view_id> --fields colourSettings
morta table views update <view_id> \
  --data '{"colourSettings": [{"columnName": "Status", "filterType": "eq", "value": "Open", "backgroundColour": "#FDE2E1", "fontColour": null, "fontBold": null, "fontItalic": null, "fontUnderline": null, "applyToEntireRow": true}]}'
```

- `colourSettings` replaces every colour rule of the View. Read the current rules first and send them back with
  yours added, or the others are lost.
- Each rule is a condition (`columnName`, `filterType`, `value`, as in a filter) and how matching cells look. It
  needs every one of `backgroundColour`, `fontColour`, `fontBold`, `fontItalic` and `fontUnderline` (`null`
  leaves that part as it was) and `applyToEntireRow` (`false` colours only the cell in `columnName`).
- A colour is `#` and six hex digits, such as `#1F6FEB`.
- The first matching rule in the list wins.
- The Table's Views can share their colour rules, so a change can show in the Table's other Views too. Say so
  when you report what you changed.

## Set up a webhook

```bash
morta notifications create --project-id <hub_id> --description 'Snags to Power Automate' \
  --webhook-url 'https://example.com/hooks/snags' \
  --data '{"tables": ["<table_id>"], "triggers": [{"resource": "table", "verb": "row_created"}, {"resource": "table", "verb": "cell_updated"}, {"resource": "table", "verb": "row_updated"}]}'
```

- Each trigger is an event type split in two at the dot: `table.row_created` is
  `{"resource": "table", "verb": "row_created"}`. Morta saves any pair without checking it, and a pair it never
  sends never fires, so use only these types (the API docs' Webhooks page lists the rest):
  - Table rows: `table.row_created`, `table.row_updated`, `table.cell_updated`, `table.row_deleted`
  - Tables: `table.created`, `table.updated`, `table.deleted`, `table.column_created`, `table.sync_completed`,
    `table.sync_error`
  - Documents: `document.created`, `document.updated`, `document.response_submitted`
  - Members: `member.created`, `member.deleted`
- A row edited in the grid sends `table.cell_updated`; rows changed through the API, an import or a sync send
  `table.row_updated`. To hear about every change to a row, give both.
- `tables` (Table IDs) and `processes` (Document IDs) limit it to those; left out, it fires for the whole Hub.
- `--webhook-url` is a full `https://` address. `customHeaders` (`[{"key": "Authorization", "value": "..."}]`)
  are sent with every request, for the receiver to check. Reading a Hub's webhooks back
  (`morta hub get-notifications`) shows those headers, so it needs the user's agreement.

## Find a template and make a Document or Hub from it

```bash
morta user list-templates --fields publicId,name,source,projectPublicId
morta document duplicate duplicate <template_id> --target-project-id <hub_id>
morta hub get-documents <hub_id> --fields publicId,name,createdAt
```

- Templates are Documents, with the Tables they embed. `source.kind` says where each comes from: the user's
  `organisation`, the Morta `community`, or another `hub` they belong to, named in `source.name`. Asked which
  templates there are, give each one's name and source.
- The copy is made in the background: the command answers with "Document duplication started successfully",
  not the copy. Wait a few seconds, then find the copy in the target Hub's Documents by the template's name, the
  newest `createdAt` (a number is added when the Hub already has a Document of that name). A template's Owners
  can instead run `morta document get-duplicated-children <template_id>`, which lists each finished copy with
  its `link`. Give the user the copy's link, `https://app.morta.io/hub/<hub_id>/document/<document_id>`.
- A copy into another Hub always brings the Tables the Document embeds. `--folder-id` files it in a folder. The
  user must be an Owner or Builder of the target Hub.
- There are no Hub templates. To start a Hub from a template, `morta hub create --name '<name>'`, then copy the
  template into the new Hub.
- To copy a whole Hub the user owns, `morta hub duplicate <hub_id>`. It runs in the background too (an email
  says when it's ready), and once it's finished `morta hub get-duplicated-children <hub_id>` lists the copy with
  its `link`.

## Send a request to a source system (passthrough)

For example, a placeholder folder in Procore's Documents tool: find the company and its job in Procore, then
create the folder there.

```bash
morta integrations create-passthrough --source-system procore --method GET \
  --path 'https://api.procore.com/rest/v1.0/companies'
morta integrations create-passthrough --source-system procore --method GET \
  --path 'https://api.procore.com/rest/v1.0/projects?company_id=<company_id>' \
  --data '{"headers": {"Procore-Company-Id": "<company_id>"}}'
morta integrations create-passthrough --source-system procore --method POST \
  --path 'https://api.procore.com/rest/v1.0/folders?project_id=<project_id>' \
  --data '{"headers": {"Procore-Company-Id": "<company_id>"}, "data": {"folder": {"name": "RFI-042 drawings"}}}'
```

- The request goes out on the user's own connection to that system (profile → Integrations), with their token
  added by Morta. Without a connection it exits 8 with "Connect your account for this integration…": tell the
  user to connect it there, and don't retry.
- `--path` is the full `https://` address from that system's own API reference, and `data` is the body it
  expects there. Morta reaches only the system's own addresses. `--source-system` is one of `procore`,
  `autodesk`, `aconex`, `viewpoint`, `viewpointfieldview`, `asite`, `sharepoint`, `revizto`, `dalux`, `asta`,
  `primavera_p6`, `projectwise`.
- Find the IDs a write needs with GET requests first, as above, or ask the user. Never guess one.
- The answer is the system's: `data.status` is its HTTP status and `data.body` its reply, and the command exits
  0 whatever they are. A 2xx status means it worked: report the ID in `data.body` (Procore's is `id`). Any
  other status is the system turning the request down: report what `data.body` says, rather than retrying with
  guesses.
- Nothing made in a source system can be undone from Morta. Before a POST, PUT, PATCH or DELETE, say what will
  be made or changed, and where, unless the user has already said exactly that.
- To send a file, give its contents as base64 in `data` with `--data-encoding base64`.
