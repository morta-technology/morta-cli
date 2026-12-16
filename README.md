# Morta CLI

The `morta` command line for [Morta](https://morta.io): read and change your Hubs, Tables, Views and Documents from a terminal, a script, or an AI agent such as Claude or Codex. It uses Morta's public API with a personal API key, so it can do what the API allows and nothing more: it acts as you, with your access.

Full guide: [docs.morta.io/cli](https://docs.morta.io/cli).

## Install

The standalone program needs no Python. On macOS or Linux:

```bash
curl -fsSL https://morta.io/install.sh | sh
```

On Windows (x64), in PowerShell:

```powershell
irm https://morta.io/install.ps1 | iex
```

The installers put `morta` in a folder of its own and add it to your PATH, so open a new terminal window before the first `morta` command.

With Python 3.10 or newer, any of these:

```bash
uv tool install morta-cli      # or run it once without installing: uvx --from morta-cli morta --help
pipx install morta-cli
pip install morta-cli
```

Check it worked with `morta --version`.

Each program, `VERSION` and `SHA256SUMS` carries a build provenance attestation: a signed record that it was built
by this repository's release workflow from the release's tag. The installers and `morta update` already check
every download against `SHA256SUMS`. To check a program you downloaded yourself, with the [GitHub CLI](https://cli.github.com):

```bash
gh attestation verify morta-linux-x64 --repo morta-technology/morta-cli
```

## Sign in

Create a personal API key in Morta under your profile, in **Integrations**, then:

```bash
morta login
```

It asks for the key (hidden as you type), checks it, and saves it in your system keychain, or in a private file where there is none. Morta runs two separate sites, UK (the default) and Canada; for a Canadian account run `morta login --region ca`. To keep several accounts, give each its own name with `--profile NAME`.

For scripts and CI, set `MORTA_API_KEY` instead of running `morta login`.

## Look around

```bash
morta whoami                                  # who you are signed in as
morta user hubs list                          # your Hubs
morta hub get-tables <hub_id>                 # a Hub's Tables
morta open 'https://app.morta.io/hub/...'     # what a link points to
morta commands --search "add rows"            # find a command by what you want to do
morta describe table views rows list          # every option of one command
```

Anywhere an ID goes, you can paste a link copied from the browser. There is a command for every operation of the public API; `morta commands` lists them all.

## Work with rows

```bash
# Read a View, filtered and sorted
morta table views rows list <view_id> \
  --filter '{"columnName": "Status", "filterType": "eq", "value": "Open"}' --sort 'Due date:asc'

# Export a Table or View to a file (no 1,000-row cap)
morta export <table_id> --format csv --out snags.csv

# Add the rows of a CSV, or update the rows that match a key column and add the rest
morta import <table_id> snags.csv
morta import <table_id> snags.csv --upsert-on Ref
```

Add `--dry-run` to any command that changes data to see the request it would send without sending it. Commands that delete data ask first, or need `--yes` when there is no terminal. Commands that create an API key or show a Hub's secrets need `--yes` too when an agent or a script runs them.

In a terminal, a long list shows its first page and says so; `--limit N` shows more and `--all` fetches everything. When the output is JSON or piped (as with an agent or a script), a list stops at 1,000 items unless you give `--limit` or `--all`. Lists that come back in one response take `--limit` and `--all` too. `--fields name,publicId` trims what is printed, and `-o json|csv|yaml|table` picks the format.

## Use it from an AI tool

```bash
morta setup
```

finds Claude Code, Claude Desktop and Codex on your computer and shows what it would change in each before it does it:

- **Claude Code** and **Codex** get the Morta skill, which teaches the agent the commands, and the `morta mcp` server, which gives it Morta as tools.
- **Claude Desktop** gets the `morta mcp` server only; it has no skill folder.

It asks before each one, keeps a copy of every settings file it edits, and changes nothing if run again. Use `--dry-run` to look first and `--yes` to skip the questions. A `morta` server entry or skill copy that you set up differently or edited by hand is left alone; `--force` replaces it. To install only the skill, run `morta skill install` (`--project` for the current folder only, `--codex` for Codex).

In Claude Code you can also install the plugin from this repository:

```
/plugin marketplace add morta-technology/morta-cli
/plugin install morta@morta
```

The plugin needs the `morta` program installed and signed in first. Claude on the web and on mobile is not supported yet.

When its output is not a terminal (an agent, a pipe, a script), `morta` prints only JSON on stdout, with no colour, spinner or prompts. The same happens with `--output json` or `MORTA_AGENT=1`. Errors are one JSON object on stderr:

```json
{"error": {"code": "not_found", "status": 404, "message": "...", "hint": "..."}}
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | worked |
| 1 | unexpected error |
| 2 | wrong usage, or a delete refused without `--yes` |
| 3 | not found (404) |
| 4 | forbidden (403): your role does not allow it |
| 5 | not signed in, or the key was rejected (401) |
| 6 | rate limited, even after retries (429) |
| 7 | Morta server error (5xx) |
| 8 | the request was refused as invalid (400 or 422) |
| 130 | interrupted |

## Settings

| Variable | Effect |
| --- | --- |
| `MORTA_API_KEY` | The API key to use, instead of a saved one |
| `MORTA_PROFILE` | The saved profile to use (default `default`) |
| `MORTA_API_URL` | Send requests to this API address instead of the region's |
| `MORTA_AGENT=1` | Behave as if driven by an agent: JSON only, no colour, spinner or prompts |
| `MORTA_NO_MASCOT` | Hide the mascot on the welcome screen and after signing in |
| `NO_COLOR` | Turn colour off |
| `MORTA_DOWNLOAD_BASE` | Where `morta update` and the installers download from (see below) |
| `MORTA_INSTALL_DIR` | Where the installers put `morta` (default `~/.morta/bin`, or `%LOCALAPPDATA%\Morta\bin` on Windows) |

`morta config list` shows the saved settings of a profile and `morta config set region ca` changes one.

## Keep it up to date

`morta update` replaces a standalone install with the latest release, after checking its SHA-256 checksum, and never installs an older version over a newer one. For an install through `uv`, `pipx` or `pip` it prints the command to run instead.

## For development

`morta update` downloads from `https://morta.io/cli/download/`. Set `MORTA_DOWNLOAD_BASE` to another base URL to try it against a mirror or a local test server. It must be `https` too (point `SSL_CERT_FILE` at a test server's certificate), and the program is still checked against that base's `SHA256SUMS`.

## About this repository

This repository is published automatically from Morta's own source with each release of the API, so it holds the whole released program but takes no pull requests. It is licensed under the Apache License 2.0 (see `LICENSE`). To report a problem or ask for something, email [support@morta.io](mailto:support@morta.io).

Each release is tagged `v<version>` and publishes the package to [PyPI](https://pypi.org/project/morta-cli/) and the standalone programs, `VERSION` and `SHA256SUMS` to its [GitHub release](https://github.com/morta-technology/morta-cli/releases).
