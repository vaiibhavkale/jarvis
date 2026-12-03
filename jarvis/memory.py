"""Jarvis's long-term memory, kept on this computer.

A small SQLite database (memory.db in the data folder) with full-text search, used as a
local retrieval store: before each AI request the few most relevant memories are looked up
and handed to the model, so it knows your people, projects, sites and preferences without
any of it living in the cloud permanently.

Two kinds of entries:
  fact          something you asked it to remember, or that it learned ("Papa is my father")
  conversation  what you asked and what it answered, so "what did I ask you yesterday" works

Nothing here needs an internet connection or a model download.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import sqlite3
import threading
from pathlib import Path

log = logging.getLogger("jarvis.memory")

_STOP = set("""a an and are as at be but by can could did do does for from had has have he her his how i if in
into is it its me my no not of on or our she so that the their them then there these they this to us was we
were what when where which who why will with would you your please jarvis sir just tell show me about""".split())


def _terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9'_-]*", text.lower())
    return [w.strip("'") for w in words if len(w) > 1 and w not in _STOP]


class Memory:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS notes(
                id INTEGER PRIMARY KEY, kind TEXT NOT NULL, text TEXT NOT NULL,
                created TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0);
            CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(text, content='notes', content_rowid='id',
                                                                  tokenize='porter unicode61');
            CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
                INSERT INTO notes_fts(rowid, text) VALUES (new.id, new.text); END;
            CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
        """)
        self._db.commit()

    # ---------------------------------------------------------------- write
    def remember(self, text: str, kind: str = "fact") -> str:
        text = " ".join((text or "").split()).strip(" .")
        if not text:
            return ""
        with self._lock:
            if kind == "fact":                 # the same fact said again is not stored twice
                row = self._db.execute("SELECT id FROM notes WHERE kind='fact' AND lower(text)=lower(?)",
                                       (text,)).fetchone()
                if row:
                    return text
            self._db.execute("INSERT INTO notes(kind, text, created) VALUES (?, ?, ?)",
                             (kind, text, dt.datetime.now().isoformat(timespec="seconds")))
            if kind == "conversation":         # keep the conversation log bounded
                self._db.execute("""DELETE FROM notes WHERE kind='conversation' AND id NOT IN
                                    (SELECT id FROM notes WHERE kind='conversation' ORDER BY id DESC LIMIT 2000)""")
            self._db.commit()
        return text

    def forget(self, about: str) -> int:
        """Delete facts matching `about`. Returns how many were removed."""
        hits = self.search(about, limit=10, kinds=("fact",))
        if not hits:
            return 0
        words = set(_terms(about))
        doomed = [h["id"] for h in hits if words and words <= set(_terms(h["text"]))] or [hits[0]["id"]]
        with self._lock:
            self._db.executemany("DELETE FROM notes WHERE id=?", [(i,) for i in doomed])
            self._db.commit()
        return len(doomed)

    # ----------------------------------------------------------------- read
    def search(self, query: str, limit: int = 5, kinds: tuple = ("fact", "conversation")) -> list[dict]:
        terms = _terms(query)
        if not terms:
            return []
        match = " OR ".join(f'"{t}"*' if len(t) > 3 else f'"{t}"' for t in terms[:12])
        marks = ",".join("?" * len(kinds))
        with self._lock:
            try:
                rows = self._db.execute(
                    f"""SELECT n.id, n.kind, n.text, n.created, bm25(notes_fts) AS score
                        FROM notes_fts JOIN notes n ON n.id = notes_fts.rowid
                        WHERE notes_fts MATCH ? AND n.kind IN ({marks})
                        ORDER BY (n.kind = 'fact') DESC, score LIMIT ?""",
                    (match, *kinds, limit)).fetchall()
            except sqlite3.OperationalError:
                log.debug("memory search failed for %r", query, exc_info=True)
                return []
            if rows:
                self._db.executemany("UPDATE notes SET used = used + 1 WHERE id=?", [(r[0],) for r in rows])
                self._db.commit()
        return [{"id": r[0], "kind": r[1], "text": r[2], "created": r[3]} for r in rows]

    def facts(self, limit: int = 200) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT text FROM notes WHERE kind='fact' ORDER BY id DESC LIMIT ?",
                                    (limit,)).fetchall()
        return [r[0] for r in rows]

    def context_for(self, request: str, limit: int = 6) -> str:
        """The memories worth showing the AI model for this request, as short lines.

        Facts are short and few, so all of them go along (up to 40) and the model judges what is
        relevant; keyword search alone misses meaning ("which editor" vs "I prefer Cursor").
        Past conversations are many, so only the best keyword matches go along.
        """
        with self._lock:
            n_facts = self._db.execute("SELECT count(*) FROM notes WHERE kind='fact'").fetchone()[0]
        if n_facts <= 40:
            facts = list(reversed(self.facts(40)))
        else:
            facts = [h["text"] for h in self.search(request, limit=12, kinds=("fact",))]
            facts += [f for f in self.facts(15) if f not in facts]
        lines = [f"- {f}" for f in facts]
        for hit in self.search(request, limit=3, kinds=("conversation",)):
            lines.append(f"- earlier ({hit['created'][:10]}): {hit['text'][:220]}")
        return "\n".join(lines)

    def close(self) -> None:
        with self._lock:
            self._db.close()
