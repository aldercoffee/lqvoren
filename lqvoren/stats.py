"""Token statistics: every finished Basalt request, kept in data/stats/usage.sqlite.

Basalt keeps only the last 100 requests per model in memory (serve/monitor.py) and lifetime totals without history
(serve/totals.py), so the launcher records each finished request itself, with statistics fields only (never the
prompt or the answer). Reconciliation against Basalt's own totals adds one "unattributed" row for requests the launcher
did not see (it was not running, or more than 100 finished between two polls), so the sums agree.

Energy is an estimate: GPU power sampled from the live state (about once a second), integrated over the time requests
run and shared between the requests running at the same moment.
"""
from __future__ import annotations

import csv
import io
import json
import math
import sqlite3
import statistics
import threading
import time
from collections import deque
from datetime import datetime, timedelta

from . import paths

DB_FILE = paths.DATA_DIR / "stats" / "usage.sqlite"
APIS = {"/v1/chat/completions": "OpenAI Chat", "/v1/messages": "Anthropic Messages", "/v1/responses": "Responses"}
RANGES = {"today": 1, "7d": 7, "30d": 30, "90d": 90, "365d": 365}

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'request',
  ts REAL NOT NULL, finished REAL, day TEXT NOT NULL, hour INTEGER NOT NULL, weekday INTEGER NOT NULL,
  version TEXT, profile TEXT, model TEXT, api TEXT,
  input INTEGER NOT NULL DEFAULT 0, reused INTEGER NOT NULL DEFAULT 0, output INTEGER NOT NULL DEFAULT 0, reasoning INTEGER,
  prompt_ms REAL, decode_ms REAL, ttft_s REAL, wall_s REAL, decode_tps REAL, prefill_tps REAL,
  draft_n INTEGER, draft_acc INTEGER, finish TEXT, http_status INTEGER, error INTEGER NOT NULL DEFAULT 0,
  energy_wh REAL NOT NULL DEFAULT 0, client TEXT
);
CREATE INDEX IF NOT EXISTS requests_ts ON requests(ts);
CREATE INDEX IF NOT EXISTS requests_day ON requests(day);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _int(v):
    n = _num(v)
    return int(n) if n is not None else None


def normalize(rec: dict) -> dict | None:
    """One Basalt monitor record (summary) as a row; None while it runs. Fields differ by API and version, so each
    figure falls back from the engine's timings to the API's usage."""
    if not rec.get("finished_at") or not rec.get("id"):
        return None
    t = rec.get("timings") if isinstance(rec.get("timings"), dict) else {}
    u = rec.get("usage") if isinstance(rec.get("usage"), dict) else {}
    reused = _int(t.get("cache_n"))
    if reused is None:
        reused = _int((u.get("prompt_tokens_details") or {}).get("cached_tokens")) if isinstance(u.get("prompt_tokens_details"), dict) else None
    if reused is None:
        reused = _int(u.get("cache_read_input_tokens")) or _int((u.get("input_tokens_details") or {}).get("cached_tokens")
                                                              if isinstance(u.get("input_tokens_details"), dict) else None)
    reused = reused or 0
    read = _int(t.get("prompt_n"))
    if read is not None:
        inp = read + reused
    else:
        inp = _int(u.get("prompt_tokens"))
        if inp is None:
            base = _int(u.get("input_tokens"))
            inp = (base + reused) if base is not None and "cache_read_input_tokens" in u else base
        inp = inp or 0
    out = _int(t.get("predicted_n"))
    if out is None:
        out = _int(u.get("completion_tokens"))
    if out is None:
        out = _int(u.get("output_tokens"))
    reasoning = None
    for d in (u.get("completion_tokens_details"), u.get("output_tokens_details")):
        if isinstance(d, dict) and _int(d.get("reasoning_tokens")) is not None:
            reasoning = _int(d.get("reasoning_tokens"))
    ts = _num(rec.get("started_at")) or time.time()
    lt = datetime.fromtimestamp(ts)
    status = _int(rec.get("http_status"))
    return {"id": str(rec["id"]), "ts": ts, "finished": _num(rec.get("finished_at")), "day": lt.strftime("%Y-%m-%d"),
            "hour": lt.hour, "weekday": lt.weekday(), "model": rec.get("model"), "api": rec.get("path"),
            "input": inp, "reused": min(reused, inp) if inp else reused, "output": out or 0, "reasoning": reasoning,
            "prompt_ms": _num(t.get("prompt_ms")), "decode_ms": _num(t.get("predicted_ms")),
            "ttft_s": _num(rec.get("first_token_s")), "wall_s": _num(rec.get("wallclock_s")),
            "decode_tps": _num(t.get("predicted_per_second")), "prefill_tps": _num(t.get("prompt_per_second")),
            "draft_n": _int(t.get("draft_n")), "draft_acc": _int(t.get("draft_n_accepted")),
            "finish": rec.get("state"), "http_status": status,
            "error": 1 if rec.get("error") or (status is not None and status >= 400) else 0}


class Stats:
    def __init__(self):
        DB_FILE.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(DB_FILE), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if "client" not in {r[1] for r in self.db.execute("PRAGMA table_info(requests)")}:
            self.db.execute("ALTER TABLE requests ADD COLUMN client TEXT")      # databases from before the gateway
        self.db.commit()
        self.client_of = lambda request_id: None          # set by the app: which caller (gateway) made a request
        self.seen: deque = deque(maxlen=2000)
        self.power: deque = deque(maxlen=7200)           # (ts, watts, requests in flight)
        self.context = {}                                # version / profile of what runs now
        self.changed = 0

    # ------------------------------------------------------------------ collecting
    def set_context(self, version: str | None, profile: str | None):
        self.context = {"version": version, "profile": profile}

    def sample_power(self, state: dict | None, fallback_watts: float | None = None):
        """One power reading from Basalt's live state: the sum of every card's power, and how many requests run."""
        if not isinstance(state, dict):
            return
        watts = None
        gpus = ((state.get("hardware") or {}).get("gpus")) or []
        vals = [_num(g.get("power")) for g in gpus if isinstance(g, dict)]
        vals = [v for v in vals if v is not None]
        if vals:
            watts = sum(vals)
        elif fallback_watts is not None:
            watts = fallback_watts
        if watts is None:
            return
        live = state.get("live") or {}
        active = _int((live.get("slots") or {}).get("active"))
        if active is None:
            active = 0 if live.get("state") in (None, "idle") else 1
        self.power.append((time.time(), watts, active))

    def _energy(self, start: float, end: float) -> float:
        """Watt-hours the GPUs drew in [start, end], each moment shared between the requests running then."""
        if not end or end <= start:
            return 0.0
        wh = 0.0
        samples = [s for s in self.power if start - 5 <= s[0] <= end + 5]
        if not samples:
            return 0.0
        for i, (ts, w, n) in enumerate(samples):
            nxt = samples[i + 1][0] if i + 1 < len(samples) else ts + 1.0
            lo, hi = max(ts, start), min(nxt, end)
            if hi > lo:
                wh += w * (hi - lo) / 3600 / max(1, n)
        if wh == 0.0:                                   # a request shorter than the sampling interval
            w = statistics.fmean(s[1] for s in samples)
            wh = w * (end - start) / 3600
        return wh

    def ingest(self, records: list) -> int:
        """Store the finished records not seen before; returns how many were new."""
        rows = []
        for rec in records:
            if not isinstance(rec, dict) or rec.get("id") in self.seen:
                continue
            r = normalize(rec)
            if not r:
                continue
            self.seen.append(r["id"])
            r.update(self.context)
            r["client"] = self.client_of(r["id"])
            r["energy_wh"] = self._energy(r["ts"], r["finished"] or r["ts"])
            rows.append(r)
        if not rows:
            return 0
        cols = list(rows[0].keys())
        with self.lock:
            cur = self.db.executemany(
                f"INSERT OR IGNORE INTO requests ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [[r[c] for c in cols] for r in rows])
            self.db.commit()
            n = cur.rowcount
        if n:
            self.changed += 1
        return n

    def reconcile(self, state: dict | None) -> dict | None:
        """Compare Basalt's lifetime totals with what was recorded since the last check; the shortfall becomes one
        'unattributed' row. Called when the launcher connects to a server, every ten minutes and before a stop."""
        if not isinstance(state, dict):
            return None
        totals = state.get("totals")
        model = (state.get("engine") or {}).get("model")
        if not isinstance(totals, dict) or not model:
            return None
        now = time.time()
        cur = {k: _num(totals.get(k)) or 0 for k in ("requests", "prompt", "reused", "written")}
        cur["since"] = totals.get("since")
        key = "recon:" + model
        with self.lock:
            row = self.db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
            prev = json.loads(row["v"]) if row else None
            result = None
            if prev and prev.get("since") == cur["since"] and cur["requests"] >= prev["requests"]:
                got = self.db.execute(
                    "SELECT COUNT(*) n, COALESCE(SUM(input),0) i, COALESCE(SUM(output),0) o, COALESCE(SUM(reused),0) r "
                    "FROM requests WHERE kind='request' AND model=? AND finished>? AND finished<=?",
                    (model, prev["at"], now)).fetchone()
                miss = {"requests": cur["requests"] - prev["requests"] - got["n"],
                        "input": cur["prompt"] - prev["prompt"] - got["i"],
                        "output": cur["written"] - prev["written"] - got["o"],
                        "reused": cur["reused"] - prev["reused"] - got["r"]}
                if miss["requests"] > 0 or miss["input"] > 1000 or miss["output"] > 200:
                    mid = (prev["at"] + now) / 2
                    lt = datetime.fromtimestamp(mid)
                    self.db.execute(
                        "INSERT INTO requests (id, kind, ts, finished, day, hour, weekday, version, profile, model, api, "
                        "input, reused, output, finish) VALUES (?, 'unattributed', ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, 'unattributed')",
                        (f"u-{int(now * 1000)}", mid, now, lt.strftime("%Y-%m-%d"), lt.hour, lt.weekday(),
                         self.context.get("version"), self.context.get("profile"), model,
                         max(0, int(miss["input"])), max(0, int(miss["reused"])), max(0, int(miss["output"]))))
                    result = miss
            self.db.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)",
                            (key, json.dumps(dict(cur, at=now))))
            self.db.commit()
        return result

    # ------------------------------------------------------------------ reading
    def _where(self, days: int | None, apis: list[str] | None, day: str | None, until: float | None = None):
        cond, args = ["1=1"], []
        if day:
            cond.append("day=?")
            args.append(day)
        elif days:
            start = datetime.combine(datetime.now().date() - timedelta(days=days - 1), datetime.min.time()).timestamp()
            cond.append("ts>=?")
            args.append(start)
        if apis:
            parts = []
            for a in apis:
                if a == "unattributed":
                    parts.append("kind='unattributed'")
                else:
                    parts.append("api=?")
                    args.append(a)
            cond.append("(" + " OR ".join(parts) + ")")
        return " AND ".join(cond), args

    def rows(self, where: str, args: list, order: str = "ts", limit: int | None = None) -> list[dict]:
        q = f"SELECT * FROM requests WHERE {where} ORDER BY {order}" + (f" LIMIT {int(limit)}" if limit else "")
        with self.lock:
            return [dict(r) for r in self.db.execute(q, args).fetchall()]

    def summary(self, rng: str = "30d", apis: list[str] | None = None, include_cache: bool = True, day: str | None = None,
                group: str = "api", prices: dict | None = None, kwh_price: float = 0.0) -> dict:
        days = RANGES.get(rng, 30)
        where, args = self._where(days, apis, day)
        rows = self.rows(where, args)
        prices = prices or {}
        span_days = 1 if day else days
        today = datetime.now().date()

        def tok(r):
            return (r["input"] if include_cache else r["input"] - r["reused"]) + r["output"]

        def cost(r):
            fresh = r["input"] - r["reused"]
            pin, pout = prices.get("input") or 0, prices.get("output") or 0
            pw = prices.get("cache_write") if prices.get("cache_write") is not None else pin
            ph = prices.get("cache_hit") if prices.get("cache_hit") is not None else pin
            return (fresh * pw + r["reused"] * ph + r["output"] * pout) / 1e6

        def gkey(r):
            if r["kind"] == "unattributed":
                return "unattributed"
            return (r["api"] or "?") if group == "api" else (r["model"] or "?")

        # per-day series for the sparklines
        dkeys = [day] if day else [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
        per_day = {k: {"tokens": 0, "requests": 0, "cost": 0.0, "wh": 0.0, "input": 0, "reused": 0} for k in dkeys}
        for r in rows:
            d = per_day.get(r["day"])
            if d is None:
                continue
            d["tokens"] += tok(r)
            d["requests"] += 1 if r["kind"] == "request" else 0
            d["cost"] += cost(r)
            d["wh"] += r["energy_wh"] or 0
            d["input"] += r["input"]
            d["reused"] += r["reused"]
        tot_tokens = sum(tok(r) for r in rows)
        tot_input = sum(r["input"] for r in rows)
        tot_reused = sum(r["reused"] for r in rows)
        tot_cost = sum(cost(r) for r in rows)
        tot_wh = sum(r["energy_wh"] or 0 for r in rows)
        n_req = sum(1 for r in rows if r["kind"] == "request")
        overview = {
            "tokens": tot_tokens, "tokens_per_day": tot_tokens / span_days, "cost": tot_cost,
            "kwh": tot_wh / 1000, "power_cost": tot_wh / 1000 * kwh_price, "saved": tot_cost - tot_wh / 1000 * kwh_price,
            "requests": n_req, "requests_per_day": n_req / span_days,
            "cache_rate": (tot_reused / tot_input) if tot_input else None,
            "series": {k: [per_day[d][k] for d in dkeys] for k in ("tokens", "requests", "cost", "wh")},
            "series_cache": [(per_day[d]["reused"] / per_day[d]["input"]) if per_day[d]["input"] else None for d in dkeys],
            "days": dkeys,
        }
        # stacked bars: hours for one day, days up to 90, weeks beyond
        if day or days == 1:
            unit = "hour"
            base = datetime.fromisoformat(day) if day else datetime.combine(today, datetime.min.time())
            starts = [base + timedelta(hours=h) for h in range(24)]
        elif days <= 90:
            unit = "day"
            starts = [datetime.combine(today - timedelta(days=i), datetime.min.time()) for i in range(days - 1, -1, -1)]
        else:
            unit = "week"
            first = today - timedelta(days=days - 1)
            first -= timedelta(days=first.weekday())
            starts = []
            d0 = datetime.combine(first, datetime.min.time())
            while d0.date() <= today:
                starts.append(d0)
                d0 += timedelta(days=7)
        edges = [s.timestamp() for s in starts]
        groups: dict[str, dict] = {}
        buckets = [dict() for _ in starts]
        for r in rows:
            g = gkey(r)
            i = _bucket(edges, r["ts"])
            if i is None:
                continue
            buckets[i][g] = buckets[i].get(g, 0) + tok(r)
            gg = groups.setdefault(g, {"key": g, "tokens": 0, "cost": 0.0, "requests": 0, "input": 0, "output": 0,
                                       "reasoning": 0, "reused": 0, "decode": [], "models": {}})
            gg["tokens"] += tok(r)
            gg["cost"] += cost(r)
            gg["requests"] += 1 if r["kind"] == "request" else 0
            gg["input"] += r["input"]
            gg["output"] += r["output"]
            gg["reasoning"] += r["reasoning"] or 0
            gg["reused"] += r["reused"]
            if r["decode_tps"]:
                gg["decode"].append(r["decode_tps"])
            mk = r["model"] or "?"
            gg["models"][mk] = gg["models"].get(mk, 0) + tok(r)
        order = sorted(groups, key=lambda g: -groups[g]["tokens"])
        detail = []
        for g in order:
            gg = groups[g]
            detail.append({k: v for k, v in gg.items() if k != "decode"} | {
                "label": _label(g, group), "share": gg["tokens"] / tot_tokens if tot_tokens else 0,
                "decode_avg": statistics.fmean(gg["decode"]) if gg["decode"] else None})
        bars = {"unit": unit, "starts": edges, "groups": order, "labels": {g: _label(g, group) for g in order},
                "values": [[b.get(g, 0) for g in order] for b in buckets]}
        return {"range": rng, "day": day, "group": group, "include_cache": include_cache, "overview": overview,
                "bars": bars, "detail": detail, "speed": self._speed(rows, dkeys), "first": self.first_ts(),
                "currency": prices.get("currency", "$")}

    def _speed(self, rows: list[dict], dkeys: list[str]) -> dict:
        real = [r for r in rows if r["kind"] == "request" and not r["error"]]

        def dist(vals):
            vals = sorted(v for v in vals if v is not None)
            if not vals:
                return None
            return {"p50": _pct(vals, 50), "p90": _pct(vals, 90), "n": len(vals)}

        by_day = {}
        for r in real:
            by_day.setdefault(r["day"], []).append(r)
        series = []
        for d in dkeys:
            rs = by_day.get(d, [])
            series.append({"day": d, "decode": dist([r["decode_tps"] for r in rs]),
                           "prefill": dist([r["prefill_tps"] for r in rs if (r["input"] - r["reused"]) >= 512]),
                           "ttft": dist([r["ttft_s"] for r in rs])})
        offered = sum(r["draft_n"] or 0 for r in real)
        accepted = sum(r["draft_acc"] or 0 for r in real)
        profiles = {}
        for r in real:
            profiles.setdefault(r["profile"] or "(Unknown profile)", []).append(r)
        by_profile = [{"profile": p, "requests": len(rs), "decode": dist([r["decode_tps"] for r in rs]),
                       "prefill": dist([r["prefill_tps"] for r in rs if (r["input"] - r["reused"]) >= 512]),
                       "ttft": dist([r["ttft_s"] for r in rs])} for p, rs in profiles.items()]
        by_profile.sort(key=lambda x: -x["requests"])
        return {"decode": dist([r["decode_tps"] for r in real]),
                "prefill": dist([r["prefill_tps"] for r in real if (r["input"] - r["reused"]) >= 512]),
                "ttft": dist([r["ttft_s"] for r in real]), "draft_accept": (accepted / offered) if offered else None,
                "series": series, "by_profile": by_profile}

    def heatmap(self, apis: list[str] | None = None, include_cache: bool = True) -> dict:
        where, args = self._where(None, apis, None)
        start = (datetime.now().date() - timedelta(days=371)).isoformat()
        tok = "input + output" if include_cache else "input - reused + output"
        with self.lock:
            days = self.db.execute(
                f"SELECT day, SUM({tok}) t, SUM(kind='request') n FROM requests WHERE {where} AND day>=? GROUP BY day",
                args + [start]).fetchall()
            top = self.db.execute(
                f"SELECT day, model, SUM({tok}) t FROM requests WHERE {where} AND day>=? GROUP BY day, model",
                args + [start]).fetchall()
            hours = self.db.execute(
                f"SELECT weekday, hour, SUM({tok}) t, SUM(kind='request') n FROM requests WHERE {where} AND day>=? "
                f"GROUP BY weekday, hour", args + [start]).fetchall()
        best: dict[str, tuple] = {}
        for r in top:
            if r["day"] not in best or r["t"] > best[r["day"]][1]:
                best[r["day"]] = (r["model"], r["t"])
        return {"days": {r["day"]: {"tokens": r["t"], "requests": r["n"], "model": best.get(r["day"], (None,))[0]} for r in days},
                "hours": [[0] * 24 for _ in range(7)] if not hours else _hours(hours), "first": self.first_ts(),
                "today": datetime.now().date().isoformat()}

    def recent(self, limit: int = 50, apis: list[str] | None = None) -> list[dict]:
        where, args = self._where(None, apis, None)
        return self.rows(where, args, order="ts DESC", limit=limit)

    def first_ts(self) -> float | None:
        with self.lock:
            r = self.db.execute("SELECT MIN(ts) t FROM requests").fetchone()
        return r["t"] if r else None

    def apis_seen(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT api, kind, COUNT(*) n FROM requests GROUP BY api, kind").fetchall()
        out = {}
        for r in rows:
            k = "unattributed" if r["kind"] == "unattributed" else r["api"]
            if k:
                out[k] = out.get(k, 0) + r["n"]
        return [{"key": k, "label": _label(k, "api"), "requests": n} for k, n in sorted(out.items(), key=lambda x: -x[1])]

    def export_csv(self) -> str:
        rows = self.rows("1=1", [])
        buf = io.StringIO()
        cols = ["id", "kind", "ts", "finished", "day", "version", "profile", "model", "api", "input", "reused", "output",
                "reasoning", "prompt_ms", "decode_ms", "ttft_s", "wall_s", "decode_tps", "prefill_tps", "draft_n",
                "draft_acc", "finish", "http_status", "error", "energy_wh"]
        w = csv.writer(buf)
        w.writerow(["time"] + cols)
        for r in rows:
            w.writerow([datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S")] + [r.get(c) for c in cols])
        return "﻿" + buf.getvalue()                 # BOM: Excel opens it as UTF-8

    def clear(self) -> int:
        with self.lock:
            n = self.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
            self.db.execute("DELETE FROM requests")
            self.db.execute("DELETE FROM meta WHERE k LIKE 'recon:%'")
            self.db.commit()
        self.seen.clear()
        return n


def _bucket(edges: list[float], ts: float):
    if not edges or ts < edges[0]:
        return None
    lo, hi = 0, len(edges) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if edges[mid] <= ts:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _hours(rows) -> list:
    grid = [[0] * 24 for _ in range(7)]
    for r in rows:
        grid[r["weekday"]][r["hour"]] = r["t"] or 0
    return grid


def _pct(sorted_vals: list, p: float):
    if not sorted_vals:
        return None
    k = max(0, min(len(sorted_vals) - 1, math.ceil(p / 100 * len(sorted_vals)) - 1))
    return sorted_vals[k]


def _label(key: str, group: str) -> str:
    if key == "unattributed":
        return "Uncategorized"
    if group == "api":
        return APIS.get(key, key or "?")
    return key or "?"
