"""Build all_tests.csv, system_results.csv and results.html from the README's test tables and the result JSON files.
    .venv/bin/python experiments/all_results/build_index.py
"""
import csv, html, json, re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
load = lambda p: json.loads((ROOT / "experiments" / p).read_text())
plain = lambda s: re.sub(r"\[([^\]]+)\]\((?!http)[^)]*\)", r"\1", s).replace("**", "").replace("`", "").replace("\\|", "|").strip()

# 1. every test, copied from the README tables
text = (ROOT / "README.md").read_text()
text = text[text.index("## Every test we ran"):text.index("### Offline code tests")]
tests = []
for part in re.split(r"\n### ", text)[1:]:
    title = re.sub(r"^\d+\. ", "", part.splitlines()[0]).replace("SEM offline feasibility (2026-12-13)", "Executable memory, offline study (shelved)")
    if "pass 6" in title:
        continue
    for line in part.splitlines():
        c = [plain(x) for x in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if line.startswith("|") and len(c) == 5 and c[0] != "Test" and not set(c[0]) <= set("-: "):
            tests.append([title] + c)
p6 = load("pass6/analysis_final_claude_final.json")
pct = lambda d: f"{100 * d['mean']:+.1f} points [{100 * d['ci95'][0]:+.1f}, {100 * d['ci95'][1]:+.1f}]"
f = p6["paired"]["E-B"]
P6 = "Generated task schema (pass 6)"
tests += [
    [P6, "Development runs", "80 requests (40 known, 40 new limits), 7 systems", "Is the generated schema ready for a final test?",
     "Against the first strengthened fixed team: +27.5 points [+17.5, +37.5]. After we showed that team the raw data format: "
     "+1.3 points [-2.5, +5.0]. So the claim was narrowed to new parts before the final run.", "experiments/pass6/approach3_dynamic_schema.txt, section 12"],
    [P6, "Final test, frozen and scored once (2026-12-31)", "251 unseen requests per system, 7 systems",
     "Does a schema generated from the data handle requests nobody planned for?",
     f"Supported for new parts (primary): 83/83 valid against 76/83, {pct(f['new_parts'])}. No gain on known requests "
     f"({pct(f['known'])}) or new limits ({pct(f['new_limits'])}).", "experiments/pass6/analysis_final_claude_final.json"],
    [P6, "Recovery after a change", "355 / 350 / 369 changes", "Does the generated schema also improve recovery?",
     "No advantage: success after the rule's first action was 350/355 (strengthened fixed team), 350/350 (hand-written "
     "schema) and 364/369 (ours).", "experiments/pass6/recovery_final_claude_final.json"]]
with open(HERE / "all_tests.csv", "w", newline="") as h:
    csv.writer(h, lineterminator="\n").writerows([["part", "test", "size", "question", "result", "where"]] + tests)

# 2. every system in every held-out test
out = []
row = lambda test, s, n, m, v, lo="", hi="": out.append([test, s, n, m, round(v, 4), lo, hi])
for test, file, n in [("Pass 1 flights (exploratory)", "results_first_pass.json", 289), ("Pass 2 flights (sealed)", "results_second_pass.json", 251),
                      ("Pass 4 restaurants", "pass4/dinner/results.json", 327), ("Pass 4 full trips", "pass4/trip/results.json", 497)]:
    res = load(file)
    learned = res.get("sources", {}).get("v1" if "Pass 1" in test else "encoder", {}).get("learned", {})
    for s, v in {**res["systems"], **learned}.items():
        for m, k in (("recovery success", "success"), ("recovery loss J", "J")):
            if isinstance(v, dict) and k in v:
                row(test, s, n, m, v[k])
for v in csv.DictReader(open(ROOT / "experiments/heldout/results/systems.csv")):
    for m, k in (("recovery success", "success"), ("recovery loss J", "J")):
        row("Pass 3 flights (sealed)", v["system"], 538, m, float(v[k]))
for arm, v in load("pass5/results.json")["arms"].items():
    row("Pass 5 mixed requests", arm, 210, "valid first plans", v["summary"]["initial_valid"])
NAMES = {"A": "pass-5 fixed team", "B": "strengthened fixed team", "C": "pass-5 Schema Agent", "D": "hand-written schema",
         "E": "generated schema (ours)", "E0": "generated schema, no reader", "G": "perfect reading (upper bound)"}
for s, v in p6["systems"].items():
    for k, x in v["valid"].items():
        row(f"Pass 6, {k.replace('_', ' ')}", NAMES[s], x["n"], "valid first plans", x["mean"], *x["ci95"])
with open(HERE / "system_results.csv", "w", newline="") as h:
    csv.writer(h, lineterminator="\n").writerows([["test", "system", "n", "measure", "value", "ci95_low", "ci95_high"]] + out)

# 3. one page to read in a browser
J = {(t, s): v for t, s, _, m, v, *_ in out if m == "recovery success"}
e = html.escape


def bars(title, note, items):
    return f"<section><h3>{e(title)}</h3><p>{e(note)}</p>" + "".join(
        f"<div class='row{' ours' if o else ''}'><span>{e(n)}</span><i><b style='width:{100 * v:.1f}%'></b></i><em>{100 * v:.1f}%</em></div>"
        for n, v, o in items) + "</section>"


lost = lambda t, rule: [("Restart the team", J[t, "existing_team"], 0), ("Our memory and rule", J[t, rule], 1)]
v = lambda s, k: p6["systems"][s]["valid"][k]["mean"]
p5 = load("pass5/results.json")["arms"]
charts = "".join([
    bars("Flights (pass 3, sealed)", "Valid plans after a change, 538 changes. +4.1 points [+2.0, +6.4].", lost("Pass 3 flights (sealed)", "dependency_rule")),
    bars("Restaurants (pass 4)", "Valid plans after a change, 327 changes. +7.1 points [+3.3, +11.6].", lost("Pass 4 restaurants", "dependency_rule")),
    bars("Full trips (pass 4)", "Valid plans after a change, 497 changes. +4.0 points [+1.1, +6.8].", lost("Pass 4 full trips", "dependency_rule")),
    bars("Mixed requests (pass 5, exploratory)", "Valid first plans, 210 requests. +11.9 points [+6.7, +17.6].",
         [("Fixed schema", p5["fixed"]["summary"]["initial_valid"], 0), ("Schema Agent", p5["schema"]["summary"]["initial_valid"], 1)]),
    bars("New kinds of parts (pass 6, frozen)", "Valid first plans, 83 requests. +8.4 points [+3.6, +14.5].",
         [("Strengthened fixed team", v("B", "new_parts"), 0), ("Generated schema", v("E", "new_parts"), 1)]),
    bars("New limits (pass 6, frozen)", "Valid first plans, 84 requests. −1.2 points [−3.6, 0.0]: no gain.",
         [("Strengthened fixed team", v("B", "new_limits"), 0), ("Generated schema", v("E", "new_limits"), 1)])])
groups = ""
for part in dict.fromkeys(t[0] for t in tests):
    groups += f"<h2>{e(part)}</h2><table class='stack'><thead><tr><th>Test<th>Size<th>Question<th>Result</tr></thead><tbody>" + "".join(
        "<tr>" + "".join(f"<td data-l='{l}'>{e(x)}</td>" for l, x in zip(("Test", "Size", "Question", "Result"), t[1:5])) + "</tr>"
        for t in tests if t[0] == part) + "</tbody></table>"
(HERE / "results.html").write_text(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent memory test results</title>
<meta name="claude:search" content="All test results of a course research project on memory and recovery for multi-agent travel planning: main comparisons as bars, then a table of every test with its size, question and result, including the negative ones.">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Libre+Caslon+Text&family=Inter:wght@400;600&display=swap">
<style>
:root{{color-scheme:light dark;--bg:light-dark(#fff,#0d1416);--ink:light-dark(#14161a,#e9eeee);--teal:light-dark(#0b5d63,#5cc0c5);--soft:light-dark(#c3c9cc,#4a5659);--rule:light-dark(#d9dddf,#2a3538)}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,system-ui,sans-serif;overflow-x:clip}}
main{{max-width:1240px;margin:auto;padding:clamp(28px,4vw,56px) max(5vw,16px)}}
h1,h2{{font-family:"Libre Caslon Text",Georgia,serif;font-weight:400;line-height:1.1}}
h1{{font-size:clamp(32px,4.6vw,50px);max-width:22ch;margin:0 0 16px}}h2{{font-size:26px;margin:48px 0 12px}}h3{{font-size:16px;margin:0}}
p{{max-width:70ch}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr));gap:28px 40px;margin-top:32px;border-top:2px solid var(--teal);padding-top:24px}}
section p{{font-size:14px;margin:2px 0 10px}}
.row{{display:grid;grid-template-columns:10.5em minmax(0,1fr) 3.6em;gap:10px;align-items:center;font-size:14px;margin:6px 0}}
.row i{{height:16px;border-bottom:1px solid var(--rule)}}.row b{{display:block;height:100%;background:var(--soft)}}.ours b{{background:var(--teal)}}.ours{{font-weight:600}}
.row em{{font-style:normal;text-align:right;font-variant-numeric:tabular-nums}}
table{{border-collapse:collapse;width:100%;font-size:14px;table-layout:fixed}}th,td{{text-align:left;vertical-align:top;padding:10px 14px 10px 0;border-top:1px solid var(--rule);overflow-wrap:anywhere}}
th:nth-child(1){{width:18%}}th:nth-child(2){{width:20%}}th:nth-child(3){{width:24%}}td:first-child{{font-weight:600}}
@media(max-width:700px){{.stack thead{{display:none}}.stack tr{{display:block;border-top:1px solid var(--rule);padding:10px 0}}.stack td{{display:block;border:0;padding:3px 0}}.stack td:not(:first-child)::before{{content:attr(data-l) ": ";font-weight:600}}}}
</style></head><body><main>
<h1>Typed memory and a simple rule beat restarting the team; learning added nothing</h1>
<p>COMS 6975 project: Ayush Verma, Arya Shidore and Sriya Rallabandi. An agent team plans trips from TravelPlanner data. When a booking changes, a rule over stored requirements decides whether to keep the plan or repair it.</p>
<p>We ran six rounds of tests, called passes, each on new held-out tasks. Brackets are 95% intervals. For restaurants and trips they weight every task equally, so they can differ slightly from the gap between the bars. Passes 1–5 used gpt-4o-mini agents and pass 6 used Claude Haiku 5.5, so pass 6 compares only with itself.</p>
<div class="grid">{charts}</div>
<h2>What did not work</h2>
<p><strong>Choosing which outcomes to collect.</strong> In the sealed third pass, decision-aware selection showed no gain over random selection at equal cost: −0.0010 [−0.0108, +0.0088] in loss.</p>
<p><strong>A learned controller.</strong> It lost to the pre-declared rule by 0.080 in loss in pass 3.</p>
<p><strong>The generated schema outside new parts.</strong> It showed no gain on familiar requests, new limits or recovery. Seven requests decide its main result, and its claim was narrowed to new parts after development, before the final run.</p>
<h2 style="font-size:36px;margin-top:64px">Every test we ran</h2>
{groups}
<h2>Data behind this page</h2>
<p>The repository folder <code>experiments/all_results/</code> has this table as a CSV file, every system's score in every held-out test, and the individual runs for passes 1, 2, 4, 5 and 6. Pass 3's individual runs are in a teammate's database; its scores are in <code>experiments/heldout/results/</code>.</p>
</main></body></html>
""")
print(len(tests), "tests;", len(out), "system scores")
