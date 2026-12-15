# Morta plugin for Claude Code

Lets Claude Code read and change Morta Hubs, Tables, Views and Documents. It brings two things:

- the Morta skill (`skills/morta`), which teaches Claude the `morta` command line;
- the `morta mcp` server (`.mcp.json`), whose tools act as the signed-in user.

## Before you install it

Install the command line and sign in, so the plugin's server can start:

```bash
pipx install morta-cli
morta login
```

`.mcp.json` starts the server as plain `morta`, so `morta` has to be on the PATH that Claude Code sees. Claude
Code started from a terminal sees that terminal's PATH; started some other way (from the Dock, the Start menu
or an IDE) it may not see `~/.morta/bin` or pipx's folder, and the server won't start. If so, run
`morta setup` instead: it registers the server by its full path.

## Without the plugin

`morta setup` does the same for Claude Code, and also sets up Claude Desktop and Codex. `morta skill install`
copies only the skill.

## For people changing it

`skills/morta` is a copy of `cli/src/morta_cli/skill`. Edit the original, then run the build
(`python -m morta_cli.build ...`, as in `.github/workflows/cli.yml`) to refresh the copy, and commit both. CI
fails when they differ. The plugin has no `version`, so Claude Code updates it with each commit;
`claude plugin validate` warns about that.
