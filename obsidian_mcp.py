#!/usr/bin/env python3
"""
Obsidian MCP server (filesystem-based).

Talks to an Obsidian vault by reading and writing the Markdown files
directly on disk. No Local REST API plugin required.

Configuration:
    Set the OBSIDIAN_VAULT_PATH environment variable to the absolute
    path of your vault folder (the folder that contains your .md files
    and the hidden .obsidian directory).

Run:
    OBSIDIAN_VAULT_PATH=/path/to/vault python obsidian_mcp.py
"""

import os
import shutil
from datetime import datetime
from pathlib import Path

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("obsidian")

# ---------------------------------------------------------------------------
# Vault resolution + path safety
# ---------------------------------------------------------------------------

def _vault_root() -> Path:
    raw = os.environ.get("OBSIDIAN_VAULT_PATH")
    if not raw:
        raise RuntimeError(
            "OBSIDIAN_VAULT_PATH is not set. Point it at your vault folder."
        )
    root = Path(raw).expanduser().resolve()
    if not root.is_dir():
        raise RuntimeError(f"Vault path does not exist or is not a folder: {root}")
    return root


def _resolve(rel_path: str) -> Path:
    """Resolve a vault-relative path and refuse to escape the vault."""
    root = _vault_root()
    # Normalise: strip leading slashes so "/notes/x" is treated as relative.
    candidate = (root / rel_path.lstrip("/\\")).resolve()
    if root not in candidate.parents and candidate != root:
        raise ValueError(f"Refusing path outside the vault: {rel_path}")
    return candidate


def _ensure_md(rel_path: str) -> str:
    """Append .md if the caller left the extension off."""
    return rel_path if rel_path.lower().endswith(".md") else rel_path + ".md"


def _iter_notes(root: Path):
    for p in root.rglob("*.md"):
        # Skip Obsidian's own config/plugin folder and the trash.
        parts = set(p.parts)
        if ".obsidian" in parts or ".trash" in parts:
            continue
        yield p


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def get_vault_info() -> str:
    """Report the vault location and a few basic stats."""
    root = _vault_root()
    notes = list(_iter_notes(root))
    total_bytes = sum(p.stat().st_size for p in notes)
    return (
        f"Vault: {root}\n"
        f"Notes: {len(notes)}\n"
        f"Total size: {total_bytes / 1024:.1f} KiB"
    )


@mcp.tool()
def list_notes(folder: str = "") -> str:
    """
    List note paths in the vault, relative to the vault root.

    folder: optional subfolder to limit the listing to (e.g. "Projects").
    """
    root = _vault_root()
    base = _resolve(folder) if folder else root
    if not base.is_dir():
        return f"Not a folder: {folder}"
    rows = sorted(
        str(p.relative_to(root)) for p in _iter_notes(base)
    )
    if not rows:
        return "No notes found."
    return "\n".join(rows)


@mcp.tool()
def read_note(path: str) -> str:
    """Return the full text of a note. `path` is vault-relative."""
    p = _resolve(_ensure_md(path))
    if not p.is_file():
        return f"Note not found: {path}"
    return p.read_text(encoding="utf-8")


@mcp.tool()
def search_notes(query: str, in_content: bool = True, in_title: bool = True) -> str:
    """
    Search notes by substring (case-insensitive).

    query:      text to look for.
    in_content: match against note body text.
    in_title:   match against the file name.
    Returns matching note paths, with the first matching line for content hits.
    """
    root = _vault_root()
    q = query.lower()
    hits: list[str] = []
    for p in _iter_notes(root):
        rel = str(p.relative_to(root))
        title_hit = in_title and q in p.name.lower()
        line_hit = None
        if in_content:
            try:
                for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                    if q in line.lower():
                        line_hit = f"  L{i}: {line.strip()[:120]}"
                        break
            except (UnicodeDecodeError, OSError):
                continue
        if title_hit or line_hit:
            hits.append(rel + (f"\n{line_hit}" if line_hit else ""))
    if not hits:
        return f"No matches for: {query}"
    return "\n".join(hits)


@mcp.tool()
def create_note(path: str, content: str = "", overwrite: bool = False) -> str:
    """
    Create a new note. `path` is vault-relative; parent folders are created.
    Fails if the note already exists unless overwrite=True.
    """
    p = _resolve(_ensure_md(path))
    if p.exists() and not overwrite:
        return f"Already exists (pass overwrite=True to replace): {path}"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {path} ({len(content)} chars)"


@mcp.tool()
def append_to_note(path: str, content: str, add_newline: bool = True) -> str:
    """Append text to the end of an existing note (creates it if missing)."""
    p = _resolve(_ensure_md(path))
    p.parent.mkdir(parents=True, exist_ok=True)
    existing = p.read_text(encoding="utf-8") if p.is_file() else ""
    sep = "\n" if (add_newline and existing and not existing.endswith("\n")) else ""
    p.write_text(existing + sep + content, encoding="utf-8")
    return f"Appended {len(content)} chars to {path}"


@mcp.tool()
def update_note(path: str, content: str) -> str:
    """Replace the entire contents of an existing note."""
    p = _resolve(_ensure_md(path))
    if not p.is_file():
        return f"Note not found (use create_note to make a new one): {path}"
    p.write_text(content, encoding="utf-8")
    return f"Updated {path} ({len(content)} chars)"


@mcp.tool()
def delete_note(path: str) -> str:
    """
    Move a note to the vault's .trash folder (soft delete, not a hard delete).
    Restore it from there in Obsidian if needed.
    """
    root = _vault_root()
    p = _resolve(_ensure_md(path))
    if not p.is_file():
        return f"Note not found: {path}"
    trash = root / ".trash"
    trash.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = trash / f"{p.stem}-{stamp}{p.suffix}"
    shutil.move(str(p), str(dest))
    return f"Moved {path} to .trash/{dest.name}"


if __name__ == "__main__":
    mcp.run()
