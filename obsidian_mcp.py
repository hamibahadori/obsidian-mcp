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


def _iter_headings(lines: list[str]):
    """
    Yield (index, level, text) for every ATX heading, skipping fenced code blocks.

    The fence tracking is not optional: notes here embed shell snippets whose
    comment lines start with "#", and treating one as an H1 would silently put a
    section boundary in the middle of a code block.
    """
    fence: str | None = None
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[0] * 3
            continue
        if not stripped.startswith("#"):
            continue
        level = len(stripped) - len(stripped.lstrip("#"))
        # An ATX heading needs whitespace after the hashes; "#hashtag" is not one.
        if 1 <= level <= 6 and stripped[level:level + 1] in (" ", "\t"):
            yield i, level, stripped[level:].strip()


def _find_heading(lines: list[str], heading: str) -> tuple[int, int]:
    """
    Locate a heading by its text and return (index, level).

    Tries exact match, then case-insensitive exact, then a unique
    case-insensitive substring. Raises ValueError if that is not exactly one
    heading -- guessing on an ambiguous match would edit the wrong section.
    """
    headings = list(_iter_headings(lines))
    if not headings:
        raise ValueError("The note contains no headings to patch.")

    wanted = heading.strip().lstrip("#").strip()
    for match_name, candidates in (
        ("exact", [h for h in headings if h[2] == wanted]),
        ("case-insensitive", [h for h in headings if h[2].lower() == wanted.lower()]),
        ("substring", [h for h in headings if wanted.lower() in h[2].lower()]),
    ):
        if len(candidates) == 1:
            index, level, _ = candidates[0]
            return index, level
        if len(candidates) > 1:
            shown = "\n".join(f"  L{i + 1}: {'#' * lv} {t}" for i, lv, t in candidates[:10])
            raise ValueError(
                f"Ambiguous heading: {len(candidates)} {match_name} matches for "
                f"{heading!r}. Pass more of the heading text.\n{shown}"
            )

    shown = "\n".join(f"  L{i + 1}: {'#' * lv} {t}" for i, lv, t in headings[:20])
    raise ValueError(
        f"No heading matched {heading!r}. First headings in the note:\n{shown}"
    )


def _section_end(lines: list[str], index: int, level: int) -> int:
    """Index of the first line after the section -- the next heading at the same or higher level."""
    for i, lv, _ in _iter_headings(lines):
        if i > index and lv <= level:
            return i
    return len(lines)


def _trim_blanks(block: list[str]) -> list[str]:
    """Drop leading and trailing blank lines from a block."""
    start, end = 0, len(block)
    while start < end and not block[start].strip():
        start += 1
    while end > start and not block[end - 1].strip():
        end -= 1
    return block[start:end]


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
def patch_note(
    path: str,
    heading: str,
    content: str,
    operation: str = "replace",
    include_heading: bool = False,
    dry_run: bool = False,
) -> str:
    """
    Edit one section of a note in place, leaving the rest of the file untouched.

    A section runs from its heading to the next heading at the same or higher
    level. Use this instead of update_note whenever only part of a long note
    changes -- update_note rewrites the whole file, which on a large note means
    round-tripping every byte to change a few lines.

    path:            vault-relative path to the note.
    heading:         heading text to target, without the leading "#"s. Matched
                     exactly, then case-insensitively, then as a unique
                     substring; an ambiguous or missing match is an error that
                     lists the candidates rather than a guess.
    content:         the Markdown to write in.
    operation:       "replace" (default), "append" (to the end of the section),
                     or "prepend" (straight after the heading line).
    include_heading: replace only -- also replace the heading line itself, so
                     the heading can be renamed in the same call.
    dry_run:         report what would change and write nothing.
    """
    if operation not in ("replace", "append", "prepend"):
        return f"Unknown operation {operation!r}: expected replace, append or prepend."

    p = _resolve(_ensure_md(path))
    if not p.is_file():
        return f"Note not found: {path}"

    # read_text normalises any CRLF to \n, and write_text translates back to the
    # platform ending on the way out -- so on Windows the file stays CRLF without
    # this code handling line endings itself. Incoming content is normalised too:
    # a \r\n that survived into the string would be written out as \r\r\n.
    lines = p.read_text(encoding="utf-8").split("\n")
    new_block = _trim_blanks(content.replace("\r\n", "\n").replace("\r", "\n").split("\n"))

    try:
        index, level = _find_heading(lines, heading)
    except ValueError as exc:
        return str(exc)

    end = _section_end(lines, index, level)
    heading_line = lines[index]
    body = _trim_blanks(lines[index + 1:end])

    if operation == "replace":
        # Slicing up to `index` drops the heading line for include_heading, and
        # up to `index + 1` keeps it -- so the heading needs no special handling.
        start = index if include_heading else index + 1
        updated = lines[:start] + new_block
    elif operation == "append":
        start = index + 1
        updated = lines[:start] + body + new_block
    else:  # prepend
        start = index + 1
        updated = lines[:start] + new_block + body

    # One blank line before whatever follows, so repeated patches stay idempotent.
    tail = lines[end:]
    updated = updated + ([""] if tail else []) + tail

    old_count = end - index
    new_count = len(updated) - len(lines) + old_count
    summary = (
        f"{'Would patch' if dry_run else 'Patched'} {path}\n"
        f"  heading: L{index + 1} {heading_line.strip()}\n"
        f"  section: lines {index + 1}-{end} ({old_count} lines) -> {new_count} lines\n"
        f"  operation: {operation}"
        + (" (heading replaced)" if include_heading and operation == "replace" else "")
    )
    if dry_run:
        return summary + "\n  (dry run -- nothing written)"

    p.write_text("\n".join(updated), encoding="utf-8")
    return summary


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
