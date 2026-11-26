# Pass 5: coordinator only (fixed schema) vs Schema Agent + coordinator

**Question.** For requests that can ask for any combination of flight, hotel and dinner, does it help to add a Schema
Agent? It would read each request, work out what is being asked for, and generate the booking schema the rest of the
system works from. Results are in [REPORT.md](REPORT.md) and `results.json`.

## The two systems

| | Coordinator only (fixed schema) | Schema Agent + coordinator |
|---|---|---|
| Understanding the request | One generic team with a **fixed schema covering all three parts**. Its search agent decides which parts to book and writes them on a `COMPONENTS:` line. | A **Schema Agent** (one LLM call, JSON mode) reads the conversation first and outputs `{"components": [...], "fields": {traveler: [...]}, "nights": n}`. |
| Team prompts and tools | Generic: all parts, all requirement fields | Generated from the schema: only the requested parts and their fields, with the parts fixed in every tool call |
| Memory encoder | All requirement kinds | Told the schema; extracts only the kinds it lists |
| Recovery coordinator | Pre-declared dependency rule on memory | Same rule |
| Agents, model, tools, replay | 3-agent MetaAgent team, `gpt-4o-mini`, the same `recover/tools/general.py` | Same |

**Requests.**
- **Types:** 7 request types × 30 = **210 requests**, the same ones for both systems: flight only, hotel only, dinner
  only, flight + hotel, flight + dinner, hotel + dinner, and all three.
- **Routes:** each request is on a different TravelPlanner database route that no earlier pass used (the final-side
  routes after pass 4's 100).
- **Travelers:** two. A states a deadline (if flying), a total budget over the requested parts, a dog (sometimes, if a
  hotel is involved) and a cuisine to avoid (if dining). Each requirement is randomly firm or flexible.
- **Wording:** varies across the requests, and sometimes leaves implicit what is not needed ("we're driving there, just
  need somewhere to sleep").

**Scoring.**
- **The hidden checker** passes a plan only if every requested part is booked and valid, every hard limit holds, and
  nothing unrequested is booked. Over-booking and under-booking are reported separately.
- **Changes:** up to 2 per request. One probes A's requirements; the other is a cancellation, a harmless update or a
  random price rise / delay. Only changes that leave a valid plan are kept.
- **Replays:** each change is replayed with every first action. Continue runs once; retrieve-and-validate and
  revise-and-validate run twice each.

## Result (fixed vs schema v2, 210 requests each)

**The Schema Agent system is better overall.**

| Measure | Fixed | Schema | Schema minus fixed [95%] |
|---|---|---|---|
| Valid initial plans | 82.4% | 94.3% | **+11.9 points** [+6.7, +17.6] |
| End-to-end success | 77.4% | 88.7% | **+11.3 points** [+6.2, +17.1] |
| Under-booking | 14.8% | 4.3% | **−10.5 points** |
| Recovery loss J (same rule coordinator) | 0.228 | 0.195 | **−0.030** [−0.059, −0.004] |
| Setup cost per request | $0.0023 | $0.0020 | about 13% lower |
| Median planning time | 20.0 s | 18.3 s | about the same |

The gain is in understanding the request. Recovery success (93.2% both) and the rule's decision accuracy (92.8% both)
are unchanged.

**By request type:**
- **Large wins:** hotel + dinner (43% → 100% valid), hotel only (73% → 90%), flight + hotel (93% → 100%).
- **Ties:** flight only, dinner only, flight + dinner.
- **One weakness:** hotel-only recovery, where loss J is 0.410 vs 0.242. The schema system's revise replays often
  stalled because its Planner recomputed the hotel cost without splitting it between the travelers, rejected the
  valid option and asked for a search it was not allowed to repeat. This is a model error, not a harness artifact,
  and was left as is.

**The v1 schema run** (`results_v1_tool_crash.json`, `REPORT_v1_tool_crash.md`) is superseded.
- **What happened:** `check_booking` crashed when the specialized team passed `None` for a table it did not need (no
  hotel in a flight + dinner request). That caused all 6 v1 flight + dinner failures.
- **Why fixed was not rerun:** the fixed team always passes every table, so it never ran that code path.
- **What was rerun:** after the fix, **all 210** schema requests were rerun into `recover_general_schema_v2`, not just
  the failures.

**Pass 5 was not frozen or pre-registered** the way passes 3-4 were. Treat it as a well-controlled comparison (same
requests, same tools, paired intervals), not a sealed test.

## Pilot fixes (applied to both systems, before the full run)

All three were harness or prompt artifacts that had nothing to do with understanding requests. After each fix both
systems' databases were reset, and the pilot data is kept in `data/pass5/pilot_*` and `experiments/pass5/pilot_*.log`.

1. **The fixed team's example code showed `show_options(["flight", "hotel", "dinner"], ...)`.** The agent copied it for
   every request, which gave 6/14 valid plans against 13/14 for the schema system. The example now uses a neutral
   placeholder (`<the list on your COMPONENTS line>`).
2. **The tools accepted only the exact names `flight`, `hotel` and `dinner`.** The fixed team wrote "flights", "hotels",
   "outbound flight" and so on, and booked nothing. The tools now accept common variants, and the fixed prompt names
   the three words. With fair tools the pilots were 12/14 for fixed and 11/14 for schema.
3. **The plan parser read only one traveler** from `PLAN: Ana = F1; Ben = F2` written on one line. It now reads every
   known traveler's `Name = F…` pair.

## Reproduce

```bash
export PYTHONPATH="$PWD" RECOVER_TABLE_DIR="$HOME/recover_tables_pass4"
docker exec recover-pg createdb -U recover recover_general_fixed     # once; likewise recover_general_schema
RECOVER_DB_URL=postgresql+psycopg://recover:recover@localhost:5433/recover_general_fixed \
  python -m recover.multi.general_run build --per-type 30             # writes the same requests to both databases
for arm in fixed schema; do
  RECOVER_DB_URL=postgresql+psycopg://recover:recover@localhost:5433/recover_general_$arm \
  RECOVER_LEDGER_PATH=$PWD/data/pass5/ledger_$arm.jsonl RECOVER_BUDGET_USD=8 \
  python -m recover.multi.general_run bank --arm $arm --workers 8
done
python -m recover.multi.general_run analyze && python -m recover.multi.general_report
python -m pytest -q tests/test_general.py      # offline, no API calls
```
