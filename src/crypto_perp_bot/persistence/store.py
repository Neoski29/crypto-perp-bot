"""SQLite persistence for bot state, trades, leverage unlock, learning."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from crypto_perp_bot.models import utcnow


class Store:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bot_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS closed_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT,
                    side TEXT,
                    entry REAL,
                    exit REAL,
                    size REAL,
                    pnl REAL,
                    fees REAL,
                    leverage REAL,
                    closed_at TEXT,
                    meta_json TEXT
                );
                CREATE TABLE IF NOT EXISTS learning_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT,
                    variable TEXT,
                    old_value TEXT,
                    new_value TEXT,
                    accepted INTEGER,
                    reason TEXT
                );
                CREATE TABLE IF NOT EXISTS open_positions (
                    symbol TEXT PRIMARY KEY,
                    side TEXT NOT NULL,
                    leverage REAL NOT NULL,
                    trail_stop REAL,
                    profit_locked INTEGER NOT NULL DEFAULT 0,
                    add_count INTEGER NOT NULL DEFAULT 0,
                    position_id TEXT,
                    opened_at TEXT,
                    legs_json TEXT NOT NULL,
                    entry_fee REAL NOT NULL DEFAULT 0,
                    live_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT
                );
                """
            )

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM bot_meta WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO bot_meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_float(self, key: str, default: float) -> float:
        v = self.get_meta(key)
        return float(v) if v is not None else default

    def get_int(self, key: str, default: int) -> int:
        v = self.get_meta(key)
        return int(v) if v is not None else default

    def get_bool(self, key: str, default: bool = False) -> bool:
        v = self.get_meta(key)
        if v is None:
            return default
        return v.lower() in ("1", "true", "yes")

    def record_closed_trade(self, trade: dict[str, Any]) -> None:
        count = self.get_int("closed_trade_count", 0) + 1
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO closed_trades
                (symbol, side, entry, exit, size, pnl, fees, leverage, closed_at, meta_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade.get("symbol"),
                    trade.get("side"),
                    trade.get("entry"),
                    trade.get("exit"),
                    trade.get("size"),
                    trade.get("pnl"),
                    trade.get("fees"),
                    trade.get("leverage"),
                    trade.get("closed_at", utcnow().isoformat()),
                    json.dumps(trade.get("meta", {})),
                ),
            )
            conn.execute(
                "INSERT INTO bot_meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("closed_trade_count", str(count)),
            )

    def closed_trade_count(self) -> int:
        return self.get_int("closed_trade_count", 0)

    def list_recent_pnls(self, n: int = 100) -> list[float]:
        """Most recent N pnls, newest first (legacy)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT pnl FROM closed_trades ORDER BY id DESC LIMIT ?", (n,)
            ).fetchall()
        return [float(r["pnl"]) for r in rows]

    def list_closed_pnls_chrono(self, n: Optional[int] = None) -> list[float]:
        """Closed-trade PnLs oldest→newest (for Sharpe stub / equity curve)."""
        with self._connect() as conn:
            if n is None:
                rows = conn.execute(
                    "SELECT pnl FROM closed_trades ORDER BY id ASC"
                ).fetchall()
            else:
                # last n in chrono order
                rows = conn.execute(
                    """
                    SELECT pnl FROM (
                        SELECT id, pnl FROM closed_trades ORDER BY id DESC LIMIT ?
                    ) sub ORDER BY id ASC
                    """,
                    (n,),
                ).fetchall()
        return [float(r["pnl"]) for r in rows]

    def list_closed_trades(self, n: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, symbol, side, entry, exit, size, pnl, fees, leverage, closed_at, meta_json
                FROM closed_trades ORDER BY id DESC LIMIT ?
                """,
                (n,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": int(r["id"]),
                    "symbol": r["symbol"],
                    "side": r["side"],
                    "entry": r["entry"],
                    "exit": r["exit"],
                    "size": r["size"],
                    "pnl": r["pnl"],
                    "fees": r["fees"],
                    "leverage": r["leverage"],
                    "closed_at": r["closed_at"],
                    "meta": json.loads(r["meta_json"] or "{}"),
                }
            )
        return out

    def log_learning(
        self,
        variable: str,
        old_value: str,
        new_value: str,
        accepted: bool,
        reason: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO learning_log(ts, variable, old_value, new_value, accepted, reason)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    utcnow().isoformat(),
                    variable,
                    old_value,
                    new_value,
                    1 if accepted else 0,
                    reason,
                ),
            )

    # --- Open positions + strategy trail live state (paper honesty across restarts) ---

    def upsert_open_position(self, row: dict[str, Any]) -> None:
        """Persist one open paper position and its strategy `_live` trail meta."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO open_positions(
                    symbol, side, leverage, trail_stop, profit_locked, add_count,
                    position_id, opened_at, legs_json, entry_fee, live_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    side = excluded.side,
                    leverage = excluded.leverage,
                    trail_stop = excluded.trail_stop,
                    profit_locked = excluded.profit_locked,
                    add_count = excluded.add_count,
                    position_id = excluded.position_id,
                    opened_at = excluded.opened_at,
                    legs_json = excluded.legs_json,
                    entry_fee = excluded.entry_fee,
                    live_json = excluded.live_json,
                    updated_at = excluded.updated_at
                """,
                (
                    row["symbol"],
                    row["side"],
                    float(row["leverage"]),
                    row.get("trail_stop"),
                    1 if row.get("profit_locked") else 0,
                    int(row.get("add_count", 0)),
                    row.get("position_id"),
                    row.get("opened_at"),
                    json.dumps(row.get("legs") or []),
                    float(row.get("entry_fee") or 0.0),
                    json.dumps(row.get("live") or {}),
                    row.get("updated_at", utcnow().isoformat()),
                ),
            )

    def delete_open_position(self, symbol: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM open_positions WHERE symbol = ?", (symbol,))

    def clear_open_positions(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM open_positions")

    def list_open_positions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT symbol, side, leverage, trail_stop, profit_locked, add_count,
                       position_id, opened_at, legs_json, entry_fee, live_json, updated_at
                FROM open_positions ORDER BY symbol ASC
                """
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "symbol": r["symbol"],
                    "side": r["side"],
                    "leverage": float(r["leverage"]),
                    "trail_stop": r["trail_stop"],
                    "profit_locked": bool(r["profit_locked"]),
                    "add_count": int(r["add_count"] or 0),
                    "position_id": r["position_id"],
                    "opened_at": r["opened_at"],
                    "legs": json.loads(r["legs_json"] or "[]"),
                    "entry_fee": float(r["entry_fee"] or 0.0),
                    "live": json.loads(r["live_json"] or "{}"),
                    "updated_at": r["updated_at"],
                }
            )
        return out

    def replace_open_positions(self, rows: list[dict[str, Any]]) -> None:
        """Atomic replace of all open positions (source of truth = in-memory matcher)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM open_positions")
            for row in rows:
                conn.execute(
                    """
                    INSERT INTO open_positions(
                        symbol, side, leverage, trail_stop, profit_locked, add_count,
                        position_id, opened_at, legs_json, entry_fee, live_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["symbol"],
                        row["side"],
                        float(row["leverage"]),
                        row.get("trail_stop"),
                        1 if row.get("profit_locked") else 0,
                        int(row.get("add_count", 0)),
                        row.get("position_id"),
                        row.get("opened_at"),
                        json.dumps(row.get("legs") or []),
                        float(row.get("entry_fee") or 0.0),
                        json.dumps(row.get("live") or {}),
                        row.get("updated_at", utcnow().isoformat()),
                    ),
                )
