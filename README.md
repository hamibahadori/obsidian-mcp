# Obsidian MCP server (filesystem-based)

A small, dependency-light MCP server that lets Claude read and write your
Obsidian vault by touching the Markdown files directly — no Local REST API
plugin, no tokens, no ports.

## What it can do

- `get_vault_info` — vault path + note count
- `list_notes` — list notes (optionally within a folder)
- `read_note` — read a note
- `search_notes` — case-insensitive search over titles and content
- `create_note` — make a new note (creates folders as needed)
- `update_note` — replace a note's contents
- `append_to_note` — add text to the end of a note
- `delete_note` — **soft** delete (moves the file to `.trash/`, never a hard delete)

Path safety is built in: any request that tries to reach outside the vault is
refused, and the hidden `.obsidian` and `.trash` folders are skipped.

## Setup

1. **Install Python 3.10+** if you don't have it.

2. **Install the MCP SDK.** A virtual environment is cleanest:

   ```bash
   python3 -m venv ~/obsidian-mcp-env
   ~/obsidian-mcp-env/bin/pip install mcp
   ```

3. **Save `obsidian_mcp.py`** somewhere stable, e.g. `~/obsidian-mcp/obsidian_mcp.py`.

## Point Claude Desktop at it

Open your Claude Desktop config file:

- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

Add (or replace your old Obsidian entry with) this block. Use **absolute paths**
for both the Python binary and the script, and set your real vault path:

```json
{
  "mcpServers": {
    "obsidian": {
      "command": "/Users/you/obsidian-mcp-env/bin/python",
      "args": ["/Users/you/obsidian-mcp/obsidian_mcp.py"],
      "env": {
        "OBSIDIAN_VAULT_PATH": "/Users/you/Documents/MyVault"
      }
    }
  }
}
```

On Windows the `command` path looks like
`C:\\Users\\you\\obsidian-mcp-env\\Scripts\\python.exe` and the vault path uses
`\\` separators.

## Replacing your old server

If your old Obsidian MCP was under the same `"obsidian"` key, just overwrite that
block with the one above — that swaps it out. If it lived under a different key,
delete that key so you don't run both at once.

Then fully quit and reopen Claude Desktop (a window reload isn't always enough).
Ask something like *"What does get_vault_info return?"* to confirm it's live.

## Troubleshooting

- **Server won't start / tools don't appear:** the `command` path is almost
  always the issue — it must be the absolute path to the Python that has `mcp`
  installed, not a bare `python`.
- **"OBSIDIAN_VAULT_PATH is not set":** the `env` block is missing or the key is
  misspelled.
- **"Vault path does not exist":** check the path and, on Windows, that
  backslashes are doubled in JSON.
- **Test it outside Claude first:**
  ```bash
  OBSIDIAN_VAULT_PATH=/path/to/vault ~/obsidian-mcp-env/bin/python ~/obsidian-mcp/obsidian_mcp.py
  ```
  It should start and wait silently (Ctrl-C to exit). Errors print here.
