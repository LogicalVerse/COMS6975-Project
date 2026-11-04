"""Replay bank as a learning dataset: contexts (change points) x actions x replicates -> outcome and cost."""
from dataclasses import dataclass, field
import statistics

import numpy as np

from recover import config
from recover.memory.state import PREDICATES


@dataclass
class Bank:
    change_ids: list
    task_ids: list                 # cluster for statistics (both histories of a pair share a task)
    X: np.ndarray                  # predicates, shape (n_contexts, n_predicates)
    outcomes: dict                 # (ctx, action, rep) -> {"success", "satisfaction", "usd", "plan_changed"}
    valid_after: list              # hidden label: pre-change plan still valid (for unnecessary-intervention metric)
    norm_usd: float                # median initial-run cost, normalizes recovery cost
    use_satisfaction: bool = False
    meta: dict = field(default_factory=dict)

    def U(self, ctx, action, rep):
        o = self.outcome(ctx, action, rep)
        return o["satisfaction"] if self.use_satisfaction else float(o["success"])

    def outcome(self, ctx, action, rep):
        # `continue` is deterministic (no LLM call), so it is stored once as replicate 1.
        return self.outcomes[(ctx, action, 1 if action == "continue" else rep)]

    def J(self, ctx, action, rep):
        return 1.0 - self.U(ctx, action, rep) + config.LAMBDA * self.outcome(ctx, action, rep)["usd"] / self.norm_usd

    def nodes(self):
        """Purchasable training nodes: (ctx, action, rep) with an observed outcome."""
        out = []
        for ctx in range(len(self.change_ids)):
            for a in config.ACTIONS:
                for rep in ([1] if a == "continue" else range(1, config.REPLICATES + 1)):
                    if (ctx, a, rep) in self.outcomes:
                        out.append((ctx, a, rep))
        return out

    def node_cost(self, node, median_replay_usd):
        usd = self.outcomes[node]["usd"]
        return max(usd, config.OBSERVE_COST_FLOOR * median_replay_usd, 1e-9)

    def complete_contexts(self):
        return [c for c in range(len(self.change_ids))
                if all((c, a, r) in self.outcomes for a in config.ACTIONS
                       for r in ([1] if a == "continue" else range(1, config.REPLICATES + 1)))]


def build_bank(store, split, initial_runs, use_satisfaction=False, source="encoder"):
    """Assemble contexts of `split` whose initial plan was valid and whose replays are complete.

    `source` selects the compact working state: "encoder" (the frozen encoder) or "gold" (hidden-spec records;
    diagnostic only). Outcomes are identical across sources."""
    from recover.memory.state import compute_predicates, observe_change
    from recover.tasks import checker
    scen = {s.scenario_id: s for s in store.get_scenarios(split)}
    replays = store.get_replays()
    states = store.get_working_states()
    by_change = {}
    for r in replays:
        by_change.setdefault(r["change_id"], []).append(r)
    change_ids, task_ids, rows, valid, outcomes = [], [], [], [], {}
    for sid, s in sorted(scen.items()):
        run = initial_runs.get(sid)
        if not run or not run["valid"]:
            continue
        for ch in store.get_changes(sid):
            if ch.change_id not in by_change:
                continue
            key = ch.change_id if source == "encoder" else f"{ch.change_id}|{source}"
            if key in states:
                preds = states[key]["predicates"]
            elif source != "encoder":
                raise KeyError(f"missing {source} working state for {ch.change_id}; run the memory2 stage")
            else:
                preds = compute_predicates(store.get_records(sid), run["plan"], checker.load_table(s.table_path),
                                           observe_change(ch))
            ctx = len(change_ids)
            for r in by_change[ch.change_id]:
                if r["action"] in config.ACTIONS or r["action"] == "existing_team":   # ablation rows stay out
                    outcomes[(ctx, r["action"], r["rep"])] = {
                        "success": bool(r["success"]), "satisfaction": r["satisfaction"], "usd": r["usd"],
                        "plan_changed": bool(r["plan_changed"]), "completed": bool(r["completed"])}
            change_ids.append(ch.change_id)
            task_ids.append(s.task_id)
            rows.append([float(preds[p]) for p in PREDICATES])
            valid.append(bool(ch.plan_valid_after))
    norm = statistics.median([r["usd"] for r in initial_runs.values() if r["usd"]] or [1.0])
    bank = Bank(change_ids, task_ids, np.array(rows).reshape(len(rows), len(PREDICATES)), outcomes, valid, norm,
                use_satisfaction, {"source": source, "routes": {s.task_id: s.route for s in scen.values()}})
    keep = bank.complete_contexts()
    return subset(bank, keep)


def subset(bank, ctxs):
    remap = {old: new for new, old in enumerate(ctxs)}
    outcomes = {(remap[c], a, r): v for (c, a, r), v in bank.outcomes.items() if c in remap}
    return Bank([bank.change_ids[c] for c in ctxs], [bank.task_ids[c] for c in ctxs],
                bank.X[ctxs] if len(ctxs) else bank.X[:0], outcomes, [bank.valid_after[c] for c in ctxs],
                bank.norm_usd, bank.use_satisfaction, dict(bank.meta))
