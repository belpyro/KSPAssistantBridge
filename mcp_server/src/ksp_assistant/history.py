from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import uuid
from pathlib import Path

from .client import BridgeClient, BridgeError


class History:
    """Recording is explicit. No background polling when no recording is active."""

    def __init__(self, path: Path, client: BridgeClient):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS recordings(id TEXT PRIMARY KEY, started_utc REAL, stopped_utc REAL, state TEXT);
            CREATE TABLE IF NOT EXISTS samples(recording_id TEXT, epoch TEXT, revision INTEGER, ut REAL, payload TEXT,
                UNIQUE(recording_id, epoch, revision));
            CREATE INDEX IF NOT EXISTS samples_recording_ut ON samples(recording_id, ut);
        """)
        self.db.execute("UPDATE recordings SET state='interrupted', stopped_utc=? WHERE state='recording'", (time.time(),))
        self.db.commit()
        self.client = client
        self.task: asyncio.Task | None = None
        self.recording_id: str | None = None
        self.last_error: str | None = None
        self.sample_count = 0

    async def start(self, hz: float = 1) -> dict:
        if not 0.2 <= hz <= 5:
            raise ValueError("Recording frequency must be 0.2..5 Hz")
        if self.task and not self.task.done():
            raise ValueError("A recording is already active")
        # Establish connection before creating a recording.
        await self.client.document("telemetry")
        self.recording_id = uuid.uuid4().hex
        self.last_error, self.sample_count = None, 0
        self.db.execute("INSERT INTO recordings VALUES(?, ?, NULL, 'recording')", (self.recording_id, time.time()))
        self.db.commit()
        self.task = asyncio.create_task(self._record(hz), name="ksp-flight-recorder")
        return self.status()

    async def _record(self, hz: float):
        errors = 0
        try:
            while True:
                started = asyncio.get_running_loop().time()
                try:
                    document = await self.client.document("telemetry")
                    cursor = self.db.execute("INSERT OR IGNORE INTO samples VALUES(?,?,?,?,?)",
                                    (self.recording_id, document["epoch"], document["revision"], document["captured_ut_s"],
                                     json.dumps(document, separators=(",", ":"))))
                    self.db.commit()
                    self.sample_count += cursor.rowcount
                    errors, self.last_error = 0, None
                except BridgeError as exc:
                    errors += 1
                    self.last_error = exc.code
                    if errors >= 10:
                        break
                await asyncio.sleep(max(0, 1 / hz - (asyncio.get_running_loop().time() - started)))
        finally:
            self.db.execute("UPDATE recordings SET stopped_utc=?, state=? WHERE id=?",
                            (time.time(), "connection_lost" if self.last_error else "stopped", self.recording_id))
            self.db.commit()

    async def stop(self) -> dict:
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        return self.status()

    def status(self) -> dict:
        return {"recording_id": self.recording_id, "active": bool(self.task and not self.task.done()),
                "samples": self.sample_count, "last_error": self.last_error}

    def list_recordings(self) -> list[dict]:
        return [dict(zip(("id", "started_utc", "stopped_utc", "state"), row))
                for row in self.db.execute("SELECT * FROM recordings ORDER BY started_utc DESC LIMIT 30")]

    def samples(self, recording_id: str, limit: int = 100, offset: int = 0) -> dict:
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("limit must be 1..1000 and offset nonnegative")
        rows = self.db.execute("SELECT payload FROM samples WHERE recording_id=? ORDER BY ut LIMIT ? OFFSET ?",
                               (recording_id, limit, offset)).fetchall()
        return {"recording_id": recording_id, "offset": offset, "items": [json.loads(row[0]) for row in rows]}

    async def close(self):
        await self.stop()
        self.db.close()
