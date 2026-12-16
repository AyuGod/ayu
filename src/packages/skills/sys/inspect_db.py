#!/usr/bin/env python3
"""
A.Y.U SQLite Database Inspector CLI.

Interactive and batch terminal utility to inspect, browse, search, and analyze
SQLite database files (.db, .sqlite, .sqlite3). Includes specialized views for
A.Y.U's cognitive memory subsystem (conversations, messages, FTS5, KV store).

Usage:
  Interactive Mode:
    python scripts/inspect_db.py
    python scripts/inspect_db.py path/to/database.db

  One-Shot CLI Commands:
    python scripts/inspect_db.py --summary
    python scripts/inspect_db.py --tables
    python scripts/inspect_db.py --table messages --limit 20
    python scripts/inspect_db.py --chat --limit 15
    python scripts/inspect_db.py --kv
    python scripts/inspect_db.py --search "Dragon Fruit"
    python scripts/inspect_db.py --sql "SELECT role, count(*) FROM messages GROUP BY role"
    python scripts/inspect_db.py --export messages --format json --output messages.json
"""

from __future__ import annotations

import argparse
import cmd
import csv
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

# Enable ANSI escape sequences on Windows
if os.name == "nt":
    os.system("")


# ── ANSI Terminal Colors ──────────────────────────────────────────────────────

class Color:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    UNDERLINE = "\033[4m"

    # Foreground colors
    BLACK = "\033[30m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"
    GRAY = "\033[90m"

    # Bright foreground colors
    B_CYAN = "\033[96m"
    B_GREEN = "\033[92m"
    B_YELLOW = "\033[93m"
    B_MAGENTA = "\033[95m"
    B_BLUE = "\033[94m"
    B_WHITE = "\033[97m"


def paint(text: str, color_code: str) -> str:
    """Wraps text in ANSI color escape codes."""
    return f"{color_code}{text}{Color.RESET}"


# ── Table Formatting Helper ───────────────────────────────────────────────────

def format_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    max_col_width: int = 50,
    wrap_chars: bool = True,
) -> str:
    """Renders a structured ASCII/Unicode box-drawing table."""
    if not headers and not rows:
        return "(empty result)"

    # Convert all cells to string representation
    str_rows: List[List[str]] = []
    for row in rows:
        str_rows.append([
            "(null)" if cell is None else str(cell).replace("\r\n", " ").replace("\n", " ")
            for cell in row
        ])

    str_headers = [str(h) for h in headers]

    # Compute column widths
    col_widths = [len(h) for h in str_headers]
    for row in str_rows:
        for i, cell in enumerate(row):
            if i < len(col_widths):
                col_widths[i] = max(col_widths[i], len(cell))
            else:
                col_widths.append(len(cell))

    # Clamp column widths to max_col_width to prevent terminal overflow
    terminal_width = shutil.get_terminal_size(fallback=(100, 24)).columns
    available_width = max(60, terminal_width - 8)
    total_raw_width = sum(col_widths) + (len(col_widths) * 3)

    if total_raw_width > available_width:
        # Scale down columns proportionately
        for i in range(len(col_widths)):
            col_widths[i] = min(max_col_width, max(8, col_widths[i]))

    # Truncate strings if necessary
    truncated_rows: List[List[str]] = []
    for row in str_rows:
        new_row = []
        for i, cell in enumerate(row):
            w = col_widths[i]
            if len(cell) > w:
                new_row.append(cell[: w - 3] + "...")
            else:
                new_row.append(cell)
        truncated_rows.append(new_row)

    # Box-drawing elements
    top_border = "┌" + "┬".join("─" * (w + 2) for w in col_widths) + "┐"
    header_sep = "├" + "┼".join("─" * (w + 2) for w in col_widths) + "┤"
    bottom_border = "└" + "┴".join("─" * (w + 2) for w in col_widths) + "┘"

    lines = [top_border]

    # Header row
    header_cells = [
        f" {paint(h.ljust(col_widths[i]), Color.BOLD + Color.B_CYAN)} "
        for i, h in enumerate(str_headers)
    ]
    lines.append("│" + "│".join(header_cells) + "│")
    lines.append(header_sep)

    # Data rows
    for row in truncated_rows:
        cells = [
            f" {row[i].ljust(col_widths[i]) if i < len(row) else ''.ljust(col_widths[i])} "
            for i in range(len(col_widths))
        ]
        lines.append("│" + "│".join(cells) + "│")

    lines.append(bottom_border)
    return "\n".join(lines)


# ── Database Inspector Core ───────────────────────────────────────────────────

class DatabaseInspector:
    """Core inspection engine for any SQLite database."""

    def __init__(self, db_path: Union[str, Path]):
        self.db_path = Path(db_path).resolve()
        if not self.db_path.exists():
            raise FileNotFoundError(f"Database file not found: {self.db_path}")

        self.conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        self.conn.row_factory = sqlite3.Row

    def close(self) -> None:
        """Closes the active database connection."""
        try:
            self.conn.close()
        except Exception:
            pass

    def get_summary(self) -> Dict[str, Any]:
        """Gathers high-level metadata, PRAGMAs, and table metrics."""
        size_bytes = self.db_path.stat().st_size
        size_kb = size_bytes / 1024.0
        size_mb = size_kb / 1024.0
        size_str = f"{size_mb:.2f} MB ({size_bytes:,} bytes)" if size_mb >= 1.0 else f"{size_kb:.2f} KB ({size_bytes:,} bytes)"

        wal_file = self.db_path.with_name(self.db_path.name + "-wal")
        wal_exists = wal_file.exists()
        wal_size = wal_file.stat().st_size if wal_exists else 0

        # PRAGMA queries
        journal_mode = self.conn.execute("PRAGMA journal_mode;").fetchone()[0]
        page_size = self.conn.execute("PRAGMA page_size;").fetchone()[0]
        page_count = self.conn.execute("PRAGMA page_count;").fetchone()[0]
        foreign_keys = self.conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        user_version = self.conn.execute("PRAGMA user_version;").fetchone()[0]

        # Table row counts
        tables = self.get_tables()
        table_stats = []
        total_rows = 0
        for tbl in tables:
            name = tbl["name"]
            # Exclude sqlite internal and fts shadow tables from simple count
            if not name.startswith("sqlite_") and not (name.endswith("_idx") or name.endswith("_data") or name.endswith("_docsize") or name.endswith("_config")):
                try:
                    count = self.conn.execute(f"SELECT count(*) FROM [{name}]").fetchone()[0]
                    total_rows += count
                    table_stats.append({"table": name, "rows": count, "type": tbl["type"]})
                except Exception:
                    table_stats.append({"table": name, "rows": "N/A", "type": tbl["type"]})

        return {
            "path": str(self.db_path),
            "filename": self.db_path.name,
            "size": size_str,
            "size_bytes": size_bytes,
            "wal_enabled": wal_exists,
            "wal_size_bytes": wal_size,
            "journal_mode": journal_mode.upper(),
            "page_size": page_size,
            "page_count": page_count,
            "foreign_keys": bool(foreign_keys),
            "user_version": user_version,
            "tables": table_stats,
            "total_rows": total_rows,
        }

    def get_tables(self) -> List[Dict[str, Any]]:
        """Returns all tables and views in the database."""
        cursor = self.conn.execute(
            """
            SELECT name, type, sql
            FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
            ORDER BY type DESC, name ASC;
            """
        )
        results = []
        for row in cursor.fetchall():
            results.append({"name": row["name"], "type": row["type"], "sql": row["sql"] or ""})
        return results

    def get_table_schema(self, table_name: str) -> str:
        """Returns the CREATE statement and column details for a table."""
        cursor = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?;", (table_name,)
        )
        row = cursor.fetchone()
        if not row or not row["sql"]:
            return f"-- Table '{table_name}' not found."

        sql = row["sql"]
        # Also retrieve column info via PRAGMA
        info_cursor = self.conn.execute(f"PRAGMA table_info([{table_name}]);")
        cols = info_cursor.fetchall()
        col_summary = []
        for c in cols:
            pk = " (PRIMARY KEY)" if c["pk"] else ""
            notnull = " NOT NULL" if c["notnull"] else ""
            default = f" DEFAULT {c['dflt_value']}" if c["dflt_value"] is not None else ""
            col_summary.append(f"  • {c['name']} [{c['type']}]{pk}{notnull}{default}")

        return f"{sql}\n\nColumn Details:\n" + "\n".join(col_summary)

    def view_table(
        self,
        table_name: str,
        limit: int = 50,
        offset: int = 0,
        where: Optional[str] = None,
        order_by: Optional[str] = None,
    ) -> Tuple[List[str], List[List[Any]], int]:
        """Returns headers, rows, and total count for a given table."""
        count_sql = f"SELECT count(*) FROM [{table_name}]"
        if where:
            count_sql += f" WHERE {where}"
        total_count = self.conn.execute(count_sql).fetchone()[0]

        query = f"SELECT * FROM [{table_name}]"
        if where:
            query += f" WHERE {where}"
        if order_by:
            query += f" ORDER BY {order_by}"
        query += f" LIMIT {limit} OFFSET {offset};"

        cursor = self.conn.execute(query)
        headers = [desc[0] for desc in cursor.description] if cursor.description else []
        rows = [list(r) for r in cursor.fetchall()]
        return headers, rows, total_count

    def execute_sql(self, sql_query: str) -> Tuple[List[str], List[List[Any]], Optional[str]]:
        """Executes arbitrary SQL query and returns headers, rows, or error message."""
        clean_sql = sql_query.strip()
        if not clean_sql:
            return [], [], "Empty query."

        try:
            cursor = self.conn.execute(clean_sql)
            if cursor.description:
                headers = [desc[0] for desc in cursor.description]
                rows = [list(r) for r in cursor.fetchall()]
                return headers, rows, None
            else:
                self.conn.commit()
                return ["Rows Affected"], [[cursor.rowcount]], None
        except Exception as err:
            return [], [], str(err)

    # ── Specialized A.Y.U Subsystem Helpers ────────────────────────────────────

    def has_ayu_schema(self) -> bool:
        """Checks if the database matches the A.Y.U memory.db schema."""
        tables = {t["name"] for t in self.get_tables()}
        return {"conversations", "messages", "memory_kv"}.issubset(tables)

    def get_conversations(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Lists recent conversation sessions with message metrics."""
        if not self.has_ayu_schema():
            return []

        query = """
            SELECT c.id, c.title, c.started_at, c.ended_at, c.status,
                   count(m.id) AS message_count
            FROM conversations c
            LEFT JOIN messages m ON c.id = m.conversation_id
            GROUP BY c.id
            ORDER BY c.started_at DESC
            LIMIT ?;
        """
        cursor = self.conn.execute(query, (limit,))
        return [dict(r) for r in cursor.fetchall()]

    def get_chat_history(
        self,
        conversation_id: Optional[str] = None,
        limit: int = 25,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Retrieves messages with role badges and content."""
        if not self.has_ayu_schema():
            return []

        if conversation_id:
            cursor = self.conn.execute(
                """
                SELECT id, conversation_id, role, content, timestamp, tokens
                FROM messages
                WHERE conversation_id = ?
                ORDER BY id ASC
                LIMIT ? OFFSET ?;
                """,
                (conversation_id, limit, offset),
            )
        else:
            cursor = self.conn.execute(
                """
                SELECT id, conversation_id, role, content, timestamp, tokens
                FROM messages
                ORDER BY id DESC
                LIMIT ? OFFSET ?;
                """,
                (limit, offset),
            )
            rows = cursor.fetchall()
            return [dict(r) for r in reversed(rows)]

        return [dict(r) for r in cursor.fetchall()]

    def get_kv_store(self) -> List[Dict[str, Any]]:
        """Retrieves all persistent Key-Value memory pairs."""
        if not self.has_ayu_schema():
            return []

        cursor = self.conn.execute(
            """
            SELECT category, key, value, updated_at
            FROM memory_kv
            ORDER BY category ASC, key ASC;
            """
        )
        return [dict(r) for r in cursor.fetchall()]

    def search_all(self, query_term: str, limit: int = 20) -> Dict[str, Any]:
        """Searches across messages (FTS5 / LIKE) and KV pairs."""
        clean_q = query_term.strip()
        results: Dict[str, Any] = {"query": clean_q, "messages": [], "kv": []}

        if not self.has_ayu_schema() or not clean_q:
            return results

        # 1. Search messages via FTS5 or LIKE
        try:
            fts_q = f'"{clean_q.replace("\"", "\"\"")}"'
            msg_cursor = self.conn.execute(
                """
                SELECT m.id, m.conversation_id, m.role, m.content, m.timestamp
                FROM messages m
                JOIN messages_fts ON m.id = messages_fts.rowid
                WHERE messages_fts MATCH ?
                ORDER BY rank
                LIMIT ?;
                """,
                (fts_q, limit),
            )
            results["messages"] = [dict(r) for r in msg_cursor.fetchall()]
        except Exception:
            like_q = f"%{clean_q}%"
            msg_cursor = self.conn.execute(
                """
                SELECT id, conversation_id, role, content, timestamp
                FROM messages
                WHERE content LIKE ?
                ORDER BY id DESC
                LIMIT ?;
                """,
                (like_q, limit),
            )
            results["messages"] = [dict(r) for r in msg_cursor.fetchall()]

        # 2. Search KV store
        kv_q = f"%{clean_q}%"
        kv_cursor = self.conn.execute(
            """
            SELECT category, key, value, updated_at
            FROM memory_kv
            WHERE lower(key) LIKE lower(?) OR lower(value) LIKE lower(?) OR lower(category) LIKE lower(?)
            ORDER BY updated_at DESC
            LIMIT ?;
            """,
            (kv_q, kv_q, kv_q, limit),
        )
        results["kv"] = [dict(r) for r in kv_cursor.fetchall()]
        return results


# ── Interactive REPL Shell ───────────────────────────────────────────────────

class InteractiveInspector(cmd.Cmd):
    """Rich interactive REPL shell for browsing and querying SQLite databases."""

    intro = ""

    def __init__(self, inspector: DatabaseInspector):
        super().__init__()
        self.inspector = inspector
        self.update_prompt()

    def update_prompt(self) -> None:
        """Sets the colored prompt indicator with current database name."""
        name = self.inspector.db_path.name
        self.prompt = f"{paint('ayu-db', Color.BOLD + Color.B_CYAN)} ({paint(name, Color.B_YELLOW)}) > "

    def print_banner(self) -> None:
        """Prints the startup welcome banner."""
        summary = self.inspector.get_summary()
        term_width = min(80, shutil.get_terminal_size(fallback=(80, 24)).columns)
        border = "═" * term_width

        print(paint(border, Color.CYAN))
        print(paint("  A.Y.U SQLite Database Inspector CLI", Color.BOLD + Color.B_WHITE))
        print(f"  Database : {paint(str(self.inspector.db_path), Color.B_GREEN)}")
        print(f"  Size     : {summary['size']}  |  Journal: {summary['journal_mode']}  |  WAL: {'Active' if summary['wal_enabled'] else 'Disabled'}")
        if self.inspector.has_ayu_schema():
            print(f"  Schema   : {paint('A.Y.U Cognitive Memory Subsystem (conversations, messages, KV)', Color.MAGENTA)}")
        print(paint(border, Color.CYAN))
        print(f"Type {paint('help', Color.BOLD)} or {paint('?', Color.BOLD)} to list commands. Type {paint('quit', Color.BOLD)} or {paint('q', Color.BOLD)} to exit.\n")

    def do_summary(self, arg: str) -> None:
        """summary - Displays comprehensive database status and table metrics."""
        summary = self.inspector.get_summary()
        print(f"\n{paint('── Database File Statistics ──────────────────────────────', Color.BOLD + Color.CYAN)}")
        print(f"  Path          : {summary['path']}")
        print(f"  File Size     : {summary['size']}")
        print(f"  Journal Mode  : {summary['journal_mode']}")
        print(f"  Page Size     : {summary['page_size']} bytes  (Total Pages: {summary['page_count']:,})")
        print(f"  WAL Enabled   : {summary['wal_enabled']} ({summary['wal_size_bytes']:,} bytes)")
        print(f"  Foreign Keys  : {summary['foreign_keys']}")
        print(f"  User Version  : {summary['user_version']}")

        print(f"\n{paint('── Table Inventory & Row Counts ─────────────────────────', Color.BOLD + Color.CYAN)}")
        headers = ["Table Name", "Type", "Row Count"]
        rows = [[t["table"], t["type"], t["rows"]] for t in summary["tables"]]
        print(format_table(headers, rows))
        print(f"  Total Rows: {paint(str(summary['total_rows']), Color.BOLD + Color.B_GREEN)}\n")

    do_info = do_summary

    def do_tables(self, arg: str) -> None:
        """tables - Lists all tables and views."""
        tables = self.inspector.get_tables()
        if not tables:
            print("No tables found.")
            return

        headers = ["Name", "Type", "Has Definition"]
        rows = [[t["name"], t["type"], "Yes" if t["sql"] else "No"] for t in tables]
        print(f"\n{format_table(headers, rows)}\n")

    do_ls = do_tables

    def do_schema(self, arg: str) -> None:
        """schema [table] - Shows the CREATE TABLE definition and column schema."""
        table_name = arg.strip()
        if not table_name:
            tables = self.inspector.get_tables()
            for t in tables:
                name = t["name"]
                if not name.startswith("sqlite_"):
                    print(f"\n{paint('── Table: ' + name, Color.BOLD + Color.B_CYAN)}")
                    print(self.inspector.get_table_schema(name))
            print()
            return

        print(f"\n{paint('── Table: ' + table_name, Color.BOLD + Color.B_CYAN)}")
        print(self.inspector.get_table_schema(table_name) + "\n")

    def do_view(self, arg: str) -> None:
        """view <table> [limit=25] [offset=0] - Browse rows from a table."""
        parts = arg.strip().split()
        if not parts:
            print("Usage: view <table> [limit=25] [offset=0]")
            return

        table_name = parts[0]
        limit = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 25
        offset = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0

        try:
            headers, rows, total = self.inspector.view_table(table_name, limit=limit, offset=offset)
            print(f"\n{paint(f'Viewing {table_name}', Color.BOLD + Color.B_CYAN)} (showing {len(rows)} of {total} rows, offset {offset}):")
            print(format_table(headers, rows))
            if offset + len(rows) < total:
                next_offset = offset + len(rows)
                print(paint(f"Tip: Run 'view {table_name} {limit} {next_offset}' to view next page.\n", Color.GRAY))
            else:
                print()
        except Exception as err:
            print(paint(f"Error viewing table '{table_name}': {err}", Color.RED))

    def do_chat(self, arg: str) -> None:
        """chat [limit=20] [session_id] - Displays turn-by-turn dialogue history with color badges."""
        if not self.inspector.has_ayu_schema():
            print("Current database does not have the A.Y.U messages table.")
            return

        parts = arg.strip().split()
        limit = 20
        session_id = None
        for p in parts:
            if p.isdigit():
                limit = int(p)
            else:
                session_id = p

        msgs = self.inspector.get_chat_history(conversation_id=session_id, limit=limit)
        if not msgs:
            print("No dialogue messages found.")
            return

        print(f"\n{paint(f'── Recent Dialogue Turns ({len(msgs)} messages) ──────────────────────────', Color.BOLD + Color.CYAN)}")
        for m in msgs:
            role = m["role"]
            ts = m.get("timestamp", "")
            content = m.get("content", "")

            # Role styling
            if role == "user":
                badge = paint("[USER]", Color.BOLD + Color.B_CYAN)
            elif role == "assistant":
                badge = paint("[A.Y.U]", Color.BOLD + Color.B_GREEN)
            elif role == "tool":
                badge = paint("[TOOL]", Color.BOLD + Color.B_YELLOW)
            else:
                badge = paint(f"[{role.upper()}]", Color.BOLD + Color.MAGENTA)

            print(f"\n{badge} {paint(ts, Color.GRAY)} (id={m['id']}, tokens={m.get('tokens', 0)})")
            print(f"  {content}")

        print(f"\n{paint('───────────────────────────────────────────────────────────────────', Color.CYAN)}\n")

    def do_convs(self, arg: str) -> None:
        """convs [limit=20] - Lists conversation sessions and turn counts."""
        if not self.inspector.has_ayu_schema():
            print("Current database does not have the A.Y.U conversations table.")
            return

        limit = int(arg.strip()) if arg.strip().isdigit() else 20
        convs = self.inspector.get_conversations(limit=limit)
        if not convs:
            print("No conversation sessions recorded.")
            return

        headers = ["Session ID", "Title", "Started At", "Status", "Messages"]
        rows = [
            [c["id"], c.get("title") or "", c.get("started_at") or "", c.get("status") or "", c.get("message_count", 0)]
            for c in convs
        ]
        print(f"\n{paint('── Conversation Sessions ─────────────────────────────────────────', Color.BOLD + Color.CYAN)}")
        print(format_table(headers, rows))
        print()

    do_sessions = do_convs

    def do_kv(self, arg: str) -> None:
        """kv - Lists all persistent Key-Value memory items grouped by category."""
        if not self.inspector.has_ayu_schema():
            print("Current database does not have the A.Y.U memory_kv table.")
            return

        items = self.inspector.get_kv_store()
        if not items:
            print("Memory KV store is empty.")
            return

        headers = ["Category", "Key", "Value", "Updated At"]
        rows = [[it["category"], it["key"], it["value"], it["updated_at"]] for it in items]
        print(f"\n{paint('── Persistent Memory Key-Value Store ─────────────────────────────', Color.BOLD + Color.CYAN)}")
        print(format_table(headers, rows))
        print(f"  Total Keys: {paint(str(len(items)), Color.BOLD + Color.B_GREEN)}\n")

    def do_search(self, arg: str) -> None:
        """search <query> - Searches across dialogue transcripts and memory KV."""
        query = arg.strip()
        if not query:
            print("Usage: search <keyword>")
            return

        res = self.inspector.search_all(query, limit=15)
        msgs = res.get("messages", [])
        kvs = res.get("kv", [])

        print(f"\n{paint(f'Search Results for \"{query}\":', Color.BOLD + Color.B_YELLOW)}")

        if kvs:
            print(f"\n  {paint('Memory KV Matches:', Color.BOLD + Color.CYAN)}")
            headers = ["Category", "Key", "Value", "Updated"]
            rows = [[k["category"], k["key"], k["value"], k["updated_at"]] for k in kvs]
            print(format_table(headers, rows))

        if msgs:
            print(f"\n  {paint('Dialogue Transcript Matches:', Color.BOLD + Color.CYAN)}")
            for m in msgs:
                role_col = Color.B_CYAN if m["role"] == "user" else Color.B_GREEN
                badge = paint(f"[{m['role'].upper()}]", role_col)
                print(f"  • {badge} {paint(m['timestamp'], Color.GRAY)}: {m['content']}")

        if not kvs and not msgs:
            print("  No matches found.\n")
        else:
            print()

    def do_sql(self, arg: str) -> None:
        """sql <SELECT ...> - Executes arbitrary SQL statement and prints result table."""
        sql = arg.strip()
        if not sql:
            print("Usage: sql <query>")
            return

        headers, rows, err = self.inspector.execute_sql(sql)
        if err:
            print(paint(f"SQL Error: {err}", Color.RED))
            return

        print(f"\n{format_table(headers, rows)}")
        print(f"Rows returned: {len(rows)}\n")

    def default(self, line: str) -> None:
        """Auto-executes SQL if line starts with SELECT, PRAGMA, EXPLAIN, or WITH."""
        stripped = line.strip()
        first_word = stripped.split()[0].upper() if stripped else ""
        if first_word in ("SELECT", "PRAGMA", "EXPLAIN", "WITH", "SHOW"):
            self.do_sql(stripped)
        else:
            print(f"Unknown command: '{line}'. Type 'help' for command list.")

    def do_export(self, arg: str) -> None:
        """export <table> [json|csv] [output_path] - Exports table data to file."""
        parts = arg.strip().split()
        if not parts:
            print("Usage: export <table> [json|csv] [output_path]")
            return

        table_name = parts[0]
        fmt = parts[1].lower() if len(parts) > 1 else "json"
        out_file = parts[2] if len(parts) > 2 else f"{table_name}.{fmt}"

        headers, rows, total = self.inspector.view_table(table_name, limit=1000000)
        out_path = Path(out_file)

        try:
            if fmt == "json":
                data = [dict(zip(headers, r)) for r in rows]
                out_path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
            elif fmt == "csv":
                with open(out_path, "w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(headers)
                    writer.writerows(rows)
            else:
                print(paint(f"Unsupported format '{fmt}'. Use 'json' or 'csv'.", Color.RED))
                return

            print(paint(f"Successfully exported {len(rows)} rows from '{table_name}' to {out_path.resolve()}", Color.GREEN))
        except Exception as err:
            print(paint(f"Export failed: {err}", Color.RED))

    def do_switch(self, arg: str) -> None:
        """switch <path_to_db> - Switches active inspection to another database file."""
        new_path = arg.strip()
        if not new_path:
            print("Usage: switch <path_to_db>")
            return

        try:
            new_inspector = DatabaseInspector(new_path)
            self.inspector.close()
            self.inspector = new_inspector
            self.update_prompt()
            print(paint(f"Switched to: {self.inspector.db_path}", Color.GREEN))
        except Exception as err:
            print(paint(f"Failed to switch database: {err}", Color.RED))

    def do_clear(self, arg: str) -> None:
        """clear - Clears the terminal screen."""
        os.system("cls" if os.name == "nt" else "clear")

    do_cls = do_clear

    def do_exit(self, arg: str) -> bool:
        """exit / quit - Closes the inspector."""
        print(paint("Closing database inspector. Goodbye!", Color.GRAY))
        self.inspector.close()
        return True

    do_quit = do_exit
    do_q = do_exit

    def emptyline(self) -> bool:
        """Do nothing on empty enter press."""
        return False


# ── Database Auto-Discovery ───────────────────────────────────────────────────

def _find_workspace_root() -> Path:
    """Resolve the A.Y.U workspace root from script location or cwd."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() or (parent / ".git").exists():
            return parent
    return Path.cwd().resolve()


def discover_db_files(root_dir: Optional[Path] = None) -> List[Path]:
    """Scans for SQLite databases across the workspace (skipping venv/git/browser-cache)."""
    search_root = (root_dir or _find_workspace_root()).resolve()
    found: List[Path] = []
    seen: set[Path] = set()

    # Priority order for core A.Y.U databases
    preferred_paths = [
        search_root / "src" / "brain" / "memory" / "vault" / "memory.db",
        search_root / "src" / "brain" / "memory" / "memory.db",
        search_root / "src" / "brain" / "cognitive" / "cognitive.db",
        search_root / ".config" / "mgc" / "messages.db",
        search_root / "src" / "tools" / "mcp" / "whatsapp-mcp" / "whatsapp-bridge" / "store" / "messages.db",
        search_root / "src" / "tools" / "mcp" / "whatsapp-mcp" / "whatsapp-bridge" / "store" / "whatsapp.db",
    ]
    for p in preferred_paths:
        if p.is_file():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                found.append(rp)

    skip_dirs = {
        ".venv",
        "venv",
        ".git",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        "ig_browser_profile",
    }
    exts = (".db", ".sqlite", ".sqlite3")

    for dirpath, dirnames, filenames in os.walk(search_root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for fname in sorted(filenames):
            if fname.lower().endswith(exts):
                p = (Path(dirpath) / fname).resolve()
                if p not in seen and p.is_file():
                    seen.add(p)
                    found.append(p)

    return found


def resolve_target_db(cli_arg: Optional[str], interactive: bool = False) -> Path:
    """Selects the target database from argument or auto-discovery."""
    if cli_arg:
        p = Path(cli_arg)
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()
        if not p.exists():
            print(paint(f"Error: Specified database does not exist: {p}", Color.RED))
            sys.exit(1)
        return p

    # Auto-discovery
    db_candidates = discover_db_files()
    if not db_candidates:
        print(paint("No SQLite database (.db) found in workspace. Please provide path: python inspect_db.py <file.db>", Color.RED))
        sys.exit(1)

    if len(db_candidates) == 1:
        return db_candidates[0]

    # If running with CLI flags or non-interactively (piped / automated), default to the primary A.Y.U database:
    if not interactive or not sys.stdin.isatty():
        return db_candidates[0]

    # Multiple databases found: prompt user in interactive terminal
    print(paint("\nMultiple SQLite databases discovered in workspace:", Color.BOLD + Color.B_CYAN))
    for i, db in enumerate(db_candidates, 1):
        size_kb = db.stat().st_size / 1024.0
        print(f"  [{i}] {db} ({size_kb:.1f} KB)")

    try:
        choice = input(paint(f"\nSelect database [1-{len(db_candidates)}, default=1]: ", Color.B_YELLOW)).strip()
        idx = int(choice) if choice.isdigit() else 1
        idx = max(1, min(idx, len(db_candidates)))
        return db_candidates[idx - 1]
    except (KeyboardInterrupt, EOFError):
        print("\nAborted.")
        sys.exit(0)


# ── CLI Argument Parser & Entry Point ─────────────────────────────────────────

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="A.Y.U SQLite Database Inspector CLI — Open, browse, search, and analyze any .db file.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("database", nargs="?", help="Path to SQLite database file (.db).")
    parser.add_argument("--summary", action="store_true", help="Print overall statistics, PRAGMAs, and table metrics.")
    parser.add_argument("--tables", action="store_true", help="List all tables and views.")
    parser.add_argument("--schema", nargs="?", const="", help="Print CREATE TABLE schema for all or specified table.")
    parser.add_argument("--table", help="View rows from a specific table.")
    parser.add_argument("--limit", type=int, default=25, help="Maximum rows to display (default: 25).")
    parser.add_argument("--offset", type=int, default=0, help="Row offset for pagination (default: 0).")
    parser.add_argument("--chat", action="store_true", help="Pretty-print dialogue history turns with colored badges.")
    parser.add_argument("--session", help="Filter dialogue turns by conversation session ID.")
    parser.add_argument("--kv", action="store_true", help="List all persistent memory Key-Value items.")
    parser.add_argument("--search", help="Full-text search across dialogue transcripts and memory KV.")
    parser.add_argument("--sql", help="Execute arbitrary SQL query and format the result table.")
    parser.add_argument("--export", help="Export table name to file.")
    parser.add_argument("--format", choices=["json", "csv"], default="json", help="Export format (json or csv).")
    parser.add_argument("--output", help="Export destination file path.")
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()

    has_command = any([
        args.summary,
        args.tables,
        args.schema is not None,
        args.table,
        args.chat,
        args.kv,
        args.search,
        args.sql,
        args.export,
    ])

    target_db = resolve_target_db(args.database, interactive=(not has_command))
    inspector = DatabaseInspector(target_db)

    if has_command:
        if args.summary:
            summary = inspector.get_summary()
            print(f"\n{paint('── Database Statistics ──────────────────────────────', Color.BOLD + Color.CYAN)}")
            print(f"Path        : {summary['path']}")
            print(f"Size        : {summary['size']}")
            print(f"Journal Mode: {summary['journal_mode']} (WAL: {summary['wal_enabled']})")
            print(f"Page Count  : {summary['page_count']:,} ({summary['page_size']} bytes/page)")
            headers = ["Table", "Type", "Rows"]
            rows = [[t["table"], t["type"], t["rows"]] for t in summary["tables"]]
            print(f"\n{format_table(headers, rows)}")
            print(f"Total Rows  : {summary['total_rows']}\n")

        if args.tables:
            tables = inspector.get_tables()
            headers = ["Table Name", "Type"]
            rows = [[t["name"], t["type"]] for t in tables]
            print(format_table(headers, rows))

        if args.schema is not None:
            tbl = args.schema.strip()
            if tbl:
                print(inspector.get_table_schema(tbl))
            else:
                for t in inspector.get_tables():
                    if not t["name"].startswith("sqlite_"):
                        print(f"\n{paint('── Table: ' + t['name'], Color.BOLD + Color.B_CYAN)}")
                        print(inspector.get_table_schema(t["name"]))

        if args.table:
            headers, rows, total = inspector.view_table(args.table, limit=args.limit, offset=args.offset)
            print(f"\nTable '{args.table}' (showing {len(rows)} of {total} rows, offset {args.offset}):")
            print(format_table(headers, rows))

        if args.chat:
            msgs = inspector.get_chat_history(conversation_id=args.session, limit=args.limit, offset=args.offset)
            print(f"\n{paint(f'── Dialogue Turns ({len(msgs)} messages) ──────────────────────────', Color.BOLD + Color.CYAN)}")
            for m in msgs:
                role = m["role"]
                badge_col = Color.B_CYAN if role == "user" else (Color.B_GREEN if role == "assistant" else Color.B_YELLOW)
                badge = paint(f"[{role.upper()}]", badge_col)
                print(f"{badge} {paint(m['timestamp'], Color.GRAY)} (id={m['id']}): {m['content']}")

        if args.kv:
            items = inspector.get_kv_store()
            headers = ["Category", "Key", "Value", "Updated At"]
            rows = [[it["category"], it["key"], it["value"], it["updated_at"]] for it in items]
            print(format_table(headers, rows))

        if args.search:
            res = inspector.search_all(args.search, limit=args.limit)
            if res["kv"]:
                print(f"\n{paint('KV Matches:', Color.BOLD + Color.CYAN)}")
                print(format_table(["Category", "Key", "Value", "Updated"], [[k["category"], k["key"], k["value"], k["updated_at"]] for k in res["kv"]]))
            if res["messages"]:
                print(f"\n{paint('Transcript Matches:', Color.BOLD + Color.CYAN)}")
                for m in res["messages"]:
                    print(f"  [{m['role'].upper()}] {m['timestamp']}: {m['content']}")

        if args.sql:
            headers, rows, err = inspector.execute_sql(args.sql)
            if err:
                print(paint(f"SQL Error: {err}", Color.RED))
                sys.exit(1)
            print(format_table(headers, rows))

        if args.export:
            headers, rows, _ = inspector.view_table(args.export, limit=1000000)
            out_file = args.output or f"{args.export}.{args.format}"
            out_path = Path(out_file)
            if args.format == "json":
                out_path.write_text(json.dumps([dict(zip(headers, r)) for r in rows], indent=2, default=str), encoding="utf-8")
            else:
                with open(out_path, "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(headers)
                    w.writerows(rows)
            print(f"Exported {len(rows)} rows to {out_path.resolve()}")

        inspector.close()
        return

    # ── Interactive REPL Mode ─────────────────────────────────────────────────
    shell = InteractiveInspector(inspector)
    shell.print_banner()
    try:
        shell.cmdloop()
    except (KeyboardInterrupt, EOFError):
        print("\nClosing database inspector.")
        inspector.close()


if __name__ == "__main__":
    main()
