"""Deterministic profile of a new dataset: the only thing the schema coordinator reads about the data.

Code computes every number here. AutoDDG (arXiv 2502.01050) found that models given only raw sample rows misstate
ranges, so the model gets global statistics computed over the data, plus about eight sample rows per table.

Per table: row count (and the sample size, for tables too large to read whole), about 8 sample rows, and per column:
  kind        number | time | duration | date | list | category | text | row_index
  null_rate, distinct, unit (for numbers written with a unit, e.g. "1,144 km")
  range       min, p10, p50, p90, max for number / time / duration (time and duration in minutes)
  top         most frequent values (category) or list items (list), with counts
  list        the delimiter and, if most items share one, the prefix (e.g. "No " in "No smoking & No parties")
Join hints link text or category columns of different tables that share most of their values (city names).

  python -m recover.dyn.profile            # writes experiments/pass6/profile.json from the TravelPlanner database
"""
import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

from recover import config
from recover.dyn import parsers as P

DB = config.TP_DB_DIR / "raw" / "database"
OUT = config.ROOT / "experiments" / "pass6"
MAX_ROWS = 50_000             # larger tables are profiled on a deterministic sample of this many rows
SAMPLE_ROWS = 8
TOP_K = 12
LIST_SEPS = (" & ", ", ", "; ", " | ")
SEED = 6


def discover(root=DB):
    """{table name: csv path} for every CSV under `root`, named by its folder (TravelPlanner layout) or file stem."""
    root = Path(root)
    out = {}
    for p in sorted(root.rglob("*.csv")):
        name = p.parent.name if p.parent != root else p.stem
        if name in out:
            name = f"{name}_{p.stem}"
        out[name] = p
    return out


def _count_rows(path):
    with open(path, "rb") as f:
        return max(sum(1 for _ in f) - 1, 0)


def read_table(path, max_rows=MAX_ROWS, seed=SEED):
    """All rows as strings, or a deterministic random sample of `max_rows` rows. Returns (DataFrame, total rows)."""
    import pandas as pd
    total = _count_rows(path)            # line count: at least the row count (quoted fields may span lines)
    if total <= max_rows:
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        return df, len(df)
    rng = random.Random(f"{seed}:{Path(path).name}")
    keep = set(rng.sample(range(1, total + 1), max_rows))
    df = pd.read_csv(path, dtype=str, keep_default_na=False, skiprows=lambda i: i > 0 and i not in keep)
    return df, total


def _quantiles(values):
    v = sorted(values)
    pick = lambda q: v[min(int(q * (len(v) - 1) + 0.5), len(v) - 1)]
    return {"min": v[0], "p10": pick(0.1), "p50": pick(0.5), "p90": pick(0.9), "max": v[-1]}


def _share(values, fn):
    ok = [fn(x) for x in values]
    good = [x for x in ok if x is not None]
    return len(good) / max(len(values), 1), good


def _list_shape(values):
    """(sep, prefix) if most values look like delimited lists of a small item vocabulary, else None."""
    best = None
    for sep in LIST_SEPS:
        multi = sum(sep in v for v in values) / max(len(values), 1)
        if multi < 0.15:
            continue
        items = [t.strip() for v in values for t in v.split(sep.strip()) if t.strip()]
        vocab = Counter(items)
        if len(vocab) > max(60, 0.05 * len(values)):
            continue
        if best is None or multi > best[2]:
            best = (sep.strip(), vocab, multi)
    if best is None:
        return None
    sep, vocab, _ = best
    words = Counter(t.split()[0] for t in vocab.elements() if t.split())
    first, n = words.most_common(1)[0] if words else ("", 0)
    prefix = f"{first} " if n >= 0.8 * sum(vocab.values()) and len(first) <= 6 else None
    return sep, prefix


def profile_column(name, raw):
    """Infer one column's kind and statistics from its raw string values."""
    values = [str(x).strip() for x in raw]
    nonnull = [v for v in values if not P.is_null(v) and v != "None"]
    n, nn = len(values), len(nonnull)
    col = {"name": name, "null_rate": round(1 - nn / max(n, 1), 4), "distinct": len(set(nonnull))}
    if nn == 0:
        return {**col, "kind": "text", "examples": []}
    if name == "" or name.lower().startswith("unnamed"):
        ints = _share(nonnull, P.number)[1]
        if len(ints) == nn and col["distinct"] == nn:
            return {**col, "kind": "row_index", "note": "a saved DataFrame index; not data"}
    for kind, fn, threshold in (("time", P.time_hhmm, 0.95), ("date", P.date, 0.95)):
        share, good = _share(nonnull, fn)
        if share >= threshold:
            out = {**col, "kind": kind, "examples": nonnull[:3]}
            if kind == "time":
                out["range_minutes"] = _quantiles(good)
            else:
                out["range"] = {"min": min(good), "max": max(good)}
            return out
    share, good = _share(nonnull, P.number)
    if share >= 0.95:
        units = Counter(re.sub(r"[\d.,\s$€£-]", "", v) for v in nonnull[:2000])
        unit = units.most_common(1)[0][0] if units else ""
        return {**col, "kind": "number", "unit": unit or None, "integer": all(float(g).is_integer() for g in good),
                "range": {k: round(v, 4) for k, v in _quantiles(good).items()}, "examples": nonnull[:3]}
    share, good = _share(nonnull, P.duration_minutes)
    if share >= 0.95 and any(re.search(r"[A-Za-z]", v) for v in nonnull[:50]):
        return {**col, "kind": "duration", "range_minutes": _quantiles(good), "examples": nonnull[:3],
                "formats": [f for f, _ in Counter(re.sub(r"\d+", "N", v) for v in nonnull).most_common(4)]}
    shape = _list_shape(nonnull)
    if shape:
        sep, prefix = shape
        items = Counter(t[len(prefix):].strip() if prefix and t.startswith(prefix) else t
                        for v in nonnull for t in P.split_list(v, sep))
        return {**col, "kind": "list", "sep": sep, "prefix": prefix, "item_count": len(items),
                "top_items": [[k, c] for k, c in items.most_common(TOP_K * 2)], "examples": nonnull[:3],
                "note": "missing values are present" if col["null_rate"] > 0 else None}
    if col["distinct"] <= 50 or col["distinct"] <= 0.01 * nn:
        return {**col, "kind": "category", "top": [[k, c] for k, c in Counter(nonnull).most_common(TOP_K)]}
    lengths = sorted(len(v) for v in nonnull)
    return {**col, "kind": "text", "avg_len": round(sum(lengths) / nn, 1), "examples": nonnull[:3]}


def _sample_rows(df, k=SAMPLE_ROWS, seed=SEED, name=""):
    """Deterministic, varied rows: the first row with a missing value (if any) plus seeded random rows."""
    rng = random.Random(f"{seed}:rows:{name}")
    idx = list(range(len(df)))
    rng.shuffle(idx)
    with_null = [i for i in idx[:2000] if (df.iloc[i] == "").any()][:1]
    pick = with_null + [i for i in idx if i not in with_null][: k - len(with_null)]
    return [{c: df.iloc[i][c] for c in df.columns if not c.lower().startswith("unnamed") and c != ""} for i in sorted(pick)]


def profile_table(name, path, max_rows=MAX_ROWS):
    df, total = read_table(path, max_rows)
    cols = [profile_column(c, df[c].tolist()) for c in df.columns]
    return {"table": name, "file": Path(path).name, "rows": total, "profiled_rows": len(df), "sampled": len(df) < total,
            "columns": cols, "sample_rows": _sample_rows(df, name=name)}, df


def join_hints(frames, profiles, min_overlap=0.5, min_distinct=20):
    """Pairs of text/category columns in different tables whose distinct values mostly overlap."""
    cand = []
    for prof in profiles:
        for col in prof["columns"]:
            if col["kind"] in ("text", "category") and col["distinct"] >= min_distinct:
                vals = {v.strip().lower() for v in frames[prof["table"]][col["name"]] if v.strip()}
                cand.append((prof["table"], col["name"], vals))
    out = []
    for i, (t1, c1, v1) in enumerate(cand):
        for t2, c2, v2 in cand[i + 1:]:
            if t1 == t2:
                continue
            small = min(len(v1), len(v2))
            ov = len(v1 & v2) / small if small else 0
            if ov >= min_overlap:
                out.append({"a": f"{t1}.{c1}", "b": f"{t2}.{c2}", "overlap": round(ov, 3), "shared_values": len(v1 & v2)})
    return sorted(out, key=lambda h: -h["overlap"])


def profile_dataset(tables=None, max_rows=MAX_ROWS):
    """Profile every table; returns (profile dict, {table: DataFrame of the rows profiled})."""
    tables = tables or discover()
    profiles, frames = [], {}
    for name, path in tables.items():
        prof, df = profile_table(name, path, max_rows)
        profiles.append(prof)
        frames[name] = df
    return {"version": 1, "max_rows": max_rows, "seed": SEED, "tables": profiles,
            "join_hints": join_hints(frames, profiles)}, frames


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(DB))
    ap.add_argument("--out", default=str(OUT / "profile.json"))
    args = ap.parse_args()
    prof, _ = profile_dataset(discover(args.root))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(prof, indent=1, default=str))
    for t in prof["tables"]:
        kinds = Counter(c["kind"] for c in t["columns"])
        print(f"{t['table']:24s} {t['rows']:>9,} rows  " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())))
    print(f"{len(prof['join_hints'])} join hints -> {args.out}")


if __name__ == "__main__":
    main()
