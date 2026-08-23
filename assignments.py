"""
Reads "assignments due" from a local folder you maintain — your Claude
assignments folder on the Desktop. No school-platform login involved (most,
like Blackboard, don't expose a public student API), so this works off two
simple conventions:

1. Just having subfolders per assignment (which you already do — "Unit 5
   Assignment", "Unit 6 Assignment", etc.) — Jarvis lists them by most
   recently modified.
2. For real due dates: add a file named "due_dates.txt" directly inside the
   assignments folder, one line per assignment:
       Unit 5 Assignment: 2026-07-10
       Unit 6 Assignment: 2026-07-14
   Jarvis will parse, sort, and flag anything due soon or overdue.
"""

import os
import datetime

import dashboard_bridge

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FOLDER = os.path.join(_HERE, "..", "Claude assignments")
ASSIGNMENTS_FOLDER = os.environ.get("ASSIGNMENTS_FOLDER", DEFAULT_FOLDER)


def get_assignments() -> str:
    """Returns your current assignments and due dates, based on the local
    assignments folder you maintain, and refreshes the dashboard panel."""
    summary = get_assignments_summary()
    dashboard_bridge.push_assignments(summary)
    return summary


def get_assignments_summary() -> str:
    folder = ASSIGNMENTS_FOLDER
    if not os.path.isdir(folder):
        return f"No assignments folder found at {folder}."

    due_file = os.path.join(folder, "due_dates.txt")
    if os.path.isfile(due_file):
        return _summarize_due_dates(due_file)
    return _summarize_folder_listing(folder)


def _summarize_due_dates(due_file: str) -> str:
    entries = []
    with open(due_file, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or ":" not in line:
                continue
            name, _, date_str = line.rpartition(":")
            name, date_str = name.strip(), date_str.strip()
            try:
                due = datetime.datetime.strptime(date_str, "%Y-%m-%d").date()
            except ValueError:
                continue
            entries.append((due, name))

    if not entries:
        return "No valid entries found in due_dates.txt (expected 'Name: YYYY-MM-DD' per line)."

    entries.sort()
    today = datetime.date.today()
    lines = []
    for due, name in entries:
        days = (due - today).days
        if days < 0:
            tag = "OVERDUE"
        elif days == 0:
            tag = "due today"
        elif days <= 3:
            tag = f"due in {days}d"
        else:
            tag = due.strftime("%b %d")
        lines.append(f"{name} — {tag}")
    return "\n".join(lines[:8])


def _summarize_folder_listing(folder: str) -> str:
    try:
        items = [d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d))]
    except Exception as e:
        return f"Couldn't read assignments folder: {e}"

    if not items:
        return "No assignment folders found."

    items.sort(key=lambda d: os.path.getmtime(os.path.join(folder, d)), reverse=True)
    listing = "\n".join(items[:8])
    return listing + "\n\n(add a due_dates.txt file in this folder for real deadlines)"
