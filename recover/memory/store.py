"""Persistent store: evidence, structured memory, plans, checkpoints, changes, replay results, decisions.

PostgreSQL in normal use (RECOVER_DB_URL), SQLite for offline tests; SQLAlchemy Core keeps one schema for both.
Evidence (exact statements) is kept separately from derived memory records, which point back to it.
"""
import json
import threading

from sqlalchemy import (JSON, Boolean, Column, Float, Integer, MetaData, String, Table, Text, create_engine,
                        insert, select, delete)

from recover import config

meta = MetaData()

scenarios = Table("scenarios", meta,
                  Column("scenario_id", String, primary_key=True), Column("split", String, index=True),
                  Column("pair_id", String), Column("data", JSON))
events = Table("events", meta,
               Column("scenario_id", String, primary_key=True), Column("event_id", String, primary_key=True),
               Column("session", Integer), Column("speaker", String), Column("text", Text))
runs = Table("runs", meta,
             Column("run_id", String, primary_key=True), Column("scenario_id", String, index=True),
             Column("kind", String), Column("completed", Boolean), Column("plan", JSON), Column("valid", Boolean),
             Column("satisfaction", Float), Column("usd", Float), Column("tokens", Integer), Column("path", JSON),
             Column("snapshot", JSON), Column("mid_snapshot", JSON), Column("output", Text))
memory_records = Table("memory_records", meta,
                       Column("id", Integer, primary_key=True, autoincrement=True),
                       Column("scenario_id", String, index=True), Column("session", Integer),
                       Column("subject", String), Column("speaker", String), Column("kind", String),
                       Column("value", String), Column("strength", String), Column("limit_value", String),
                       Column("source_event_ids", JSON), Column("version", Integer), Column("status", String))
changes = Table("changes", meta,
                Column("change_id", String, primary_key=True), Column("scenario_id", String, index=True),
                Column("data", JSON))
replay_results = Table("replay_results", meta,
                       Column("key", String, primary_key=True), Column("change_id", String, index=True),
                       Column("scenario_id", String), Column("action", String), Column("rep", Integer),
                       Column("completed", Boolean), Column("plan", JSON), Column("success", Boolean),
                       Column("satisfaction", Float), Column("plan_changed", Boolean), Column("usd", Float),
                       Column("tokens", Integer), Column("path", JSON), Column("versions", JSON),
                       Column("output", Text), Column("trace", JSON))
decisions = Table("decisions", meta,
                  Column("key", String, primary_key=True), Column("system", String, index=True),
                  Column("change_id", String), Column("action", String), Column("usd", Float),
                  Column("rationale", Text))
# Harness (recover/runtime/harness.py): evidence log, checkpoints, and outcome rows of isolated branches.
run_events = Table("run_events", meta,
                   Column("run_id", String, primary_key=True), Column("seq", Integer, primary_key=True),
                   Column("project_id", String, index=True), Column("session_id", String), Column("user_id", String),
                   Column("kind", String), Column("data", JSON))
checkpoints = Table("checkpoints", meta,
                    Column("checkpoint_id", String, primary_key=True), Column("project_id", String, index=True),
                    Column("run_id", String), Column("data", JSON))
# latest attempt per project run / branch key; earlier attempts' events stay in run_events under their own run_id
outcomes = Table("outcomes", meta,
                 Column("key", String, primary_key=True), Column("checkpoint_id", String, index=True),
                 Column("status", String), Column("attempt", Integer), Column("data", JSON))
working_states = Table("working_states", meta,
                       Column("change_id", String, primary_key=True), Column("scenario_id", String),
                       Column("predicates", JSON), Column("version", String))


class Store:
    def __init__(self, url=None):
        url = url or config.DB_URL
        if url.startswith("sqlite"):
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            self.engine = create_engine(url, connect_args={"check_same_thread": False})
        else:
            self.engine = create_engine(url, pool_size=16, max_overflow=8)
        self._lock = threading.Lock() if url.startswith("sqlite") else None
        meta.create_all(self.engine)

    def _write(self, fn):
        if self._lock:
            with self._lock, self.engine.begin() as conn:
                return fn(conn)
        with self.engine.begin() as conn:
            return fn(conn)

    def _rows(self, stmt):
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def _upsert(self, table, key_cols, row):
        def fn(conn):
            cond = [table.c[k] == row[k] for k in key_cols]
            conn.execute(delete(table).where(*cond))
            conn.execute(insert(table).values(**row))
        self._write(fn)

    # scenarios + evidence
    def put_scenario(self, scenario):
        self._upsert(scenarios, ["scenario_id"], {"scenario_id": scenario.scenario_id, "split": scenario.split,
                                                  "pair_id": scenario.pair_id, "data": scenario.to_dict()})
        for e in scenario.events:
            self._upsert(events, ["scenario_id", "event_id"],
                         {"scenario_id": scenario.scenario_id, "event_id": e["event_id"], "session": e["session"],
                          "speaker": e["speaker"], "text": e["text"]})

    def get_scenarios(self, split=None):
        from recover.tasks.spec import Scenario
        stmt = select(scenarios) if split is None else select(scenarios).where(scenarios.c.split == split)
        return [Scenario.from_dict(r["data"]) for r in sorted(self._rows(stmt), key=lambda r: r["scenario_id"])]

    def get_events(self, scenario_id, event_ids=None):
        rows = self._rows(select(events).where(events.c.scenario_id == scenario_id))
        if event_ids is not None:
            rows = [r for r in rows if r["event_id"] in set(event_ids)]
        return sorted(rows, key=lambda r: int(r["event_id"][1:]))

    # runs (initial plans + checkpoints)
    def put_run(self, row):
        self._upsert(runs, ["run_id"], row)

    def get_run(self, run_id):
        rows = self._rows(select(runs).where(runs.c.run_id == run_id))
        return rows[0] if rows else None

    def get_runs(self, kind=None):
        stmt = select(runs) if kind is None else select(runs).where(runs.c.kind == kind)
        return self._rows(stmt)

    # memory records
    # Records of different encoder versions coexist; `status` names the version ("confirmed" = encoder v1).
    def put_records(self, scenario_id, session, records, status="confirmed"):
        def fn(conn):
            conn.execute(delete(memory_records).where(memory_records.c.scenario_id == scenario_id,
                                                      memory_records.c.session == session,
                                                      memory_records.c.status == status))
            for r in records:
                conn.execute(insert(memory_records).values(scenario_id=scenario_id, session=session,
                                                           **{**r, "status": status}))
        self._write(fn)

    def get_records(self, scenario_id, max_session=None, status="confirmed"):
        rows = self._rows(select(memory_records).where(memory_records.c.scenario_id == scenario_id,
                                                       memory_records.c.status == status))
        if max_session is not None:
            rows = [r for r in rows if r["session"] <= max_session]
        return sorted(rows, key=lambda r: (r["session"], r["id"]))

    # changes
    def put_change(self, change):
        self._upsert(changes, ["change_id"], {"change_id": change.change_id, "scenario_id": change.scenario_id,
                                              "data": change.to_dict()})

    def get_changes(self, scenario_id=None):
        from recover.tasks.spec import Change
        stmt = select(changes) if scenario_id is None else select(changes).where(changes.c.scenario_id == scenario_id)
        return [Change.from_dict(r["data"]) for r in sorted(self._rows(stmt), key=lambda r: r["change_id"])]

    # replay bank
    def has_replay(self, key):
        return bool(self._rows(select(replay_results.c.key).where(replay_results.c.key == key)))

    def put_replay(self, row):
        self._upsert(replay_results, ["key"], row)

    def get_replays(self):
        return self._rows(select(replay_results))

    # coordinator decisions
    def put_decision(self, row):
        self._upsert(decisions, ["key"], row)

    def get_decisions(self, system=None):
        stmt = select(decisions) if system is None else select(decisions).where(decisions.c.system == system)
        return self._rows(stmt)

    # working state (compact memory at decision time)
    def put_working_state(self, change_id, scenario_id, predicates, version):
        self._upsert(working_states, ["change_id"], {"change_id": change_id, "scenario_id": scenario_id,
                                                     "predicates": predicates, "version": version})

    def get_working_states(self):
        return {r["change_id"]: r for r in self._rows(select(working_states))}

    # harness: a run's events and its result row are committed together, once (re-committing replaces, never appends)
    def commit_run(self, events, checkpoint=None, outcome=None):
        def fn(conn):
            for run_id in {e["run_id"] for e in events}:
                conn.execute(delete(run_events).where(run_events.c.run_id == run_id))
            if events:
                conn.execute(insert(run_events), events)
            for table, key, row in ((checkpoints, "checkpoint_id", checkpoint), (outcomes, "key", outcome)):
                if row is not None:
                    conn.execute(delete(table).where(table.c[key] == row[key]))
                    conn.execute(insert(table).values(**row))
        self._write(fn)

    def get_run_events(self, run_id=None, project_id=None):
        stmt = select(run_events)
        if run_id is not None:
            stmt = stmt.where(run_events.c.run_id == run_id)
        if project_id is not None:
            stmt = stmt.where(run_events.c.project_id == project_id)
        return sorted(self._rows(stmt), key=lambda r: (r["run_id"], r["seq"]))

    def get_checkpoint(self, checkpoint_id=None, run_id=None):
        stmt = select(checkpoints).where(checkpoints.c.checkpoint_id == checkpoint_id) if checkpoint_id else \
            select(checkpoints).where(checkpoints.c.run_id == run_id)
        rows = self._rows(stmt)
        return rows[0]["data"] if rows else None

    def get_checkpoints(self):
        return [r["data"] for r in self._rows(select(checkpoints))]

    def get_outcome(self, key):
        rows = self._rows(select(outcomes).where(outcomes.c.key == key))
        return rows[0] if rows else None

    def get_outcomes(self, checkpoint_id=None):
        stmt = select(outcomes) if checkpoint_id is None else select(outcomes).where(
            outcomes.c.checkpoint_id == checkpoint_id)
        return self._rows(stmt)

    def reset(self):
        meta.drop_all(self.engine)
        meta.create_all(self.engine)


def dumps(obj):
    return json.loads(json.dumps(obj, default=str))
