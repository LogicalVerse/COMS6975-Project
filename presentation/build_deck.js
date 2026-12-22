// Mid-project review deck for "Learning What to Remember and When to Intervene in Multi-Agent Systems".
// Numbers come from HANDOFF.md / README.md / midterm.md on main and experiments/heldout/results/* on Sriya/third-pass.
const pptxgen = require("pptxgenjs");
const React = require("react");
const RDS = require("react-dom/server");
const sharp = require("sharp");
const lu = require("react-icons/lu");
const SK = "/Users/aryarohitshidore/.claude/skills/synced/6606254f-abf6-4104-9f2a-56ba45526456_7f411f87-72af-4bb0-b283-dfac52b4e097/pptx";
const { applyTheme } = require(SK + "/scripts/apply_theme.js");
const OUT = process.argv[2] || "mid_review.pptx";

const THEME = {
  name: "Remember and Intervene",
  headFontFace: "Georgia",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "1B2A41", lt1: "FFFFFF", dk2: "1C2B45", lt2: "F6F4EF",
    accent1: "2E6A93", accent2: "9A6240", accent3: "CDA67E", accent4: "E6EDF4",
    accent5: "3F7D5C", accent6: "B4533A", hlink: "2E6A93", folHlink: "9A6240",
  },
};
const HX = THEME.colors;
const MUTED = "566170";
const LINE = "E2DDD3";
const ONDARK = "C3CCDA";
const GRAYBAR = "9AA3AF";
const LIGHTGRAY = "C9CED6";
const HEAD = "+mj-lt";
const NUM = "+mn-lt"; // big stats: body font, lining numerals
const CHARTFONT = "+mn-lt";

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5 in
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "Learning What to Remember and When to Intervene: mid-project review";
pres.author = "Ayush Verma, Arya Shidore, Sriya Rallabandi";
pres.subject = "COMS6975 mid-project review";
const C = pres.SchemeColor;

// ---------- layouts ----------
pres.defineSlideMaster({
  title: "TITLE_DARK",
  background: { color: C.text2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", align: "left", x: 0.9, y: 1.55, w: 11.5, h: 2.9, fontSize: 48, bold: true, color: C.background1, valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background2 },
  objects: [
    { placeholder: { options: { name: "kicker", type: "body", x: 0.7, y: 0.42, w: 11.93, h: 0.32, fontSize: 12, bold: true, color: C.accent2, charSpacing: 2.5, margin: 0, valign: "middle" }, text: "" } },
    { placeholder: { options: { name: "title", type: "title", align: "left", x: 0.7, y: 0.76, w: 11.93, h: 0.8, fontSize: 36, bold: true, color: C.text1, margin: 0, valign: "top" }, text: "" } },
  ],
  slideNumber: { x: 12.13, y: 7.02, w: 0.5, h: 0.28, fontSize: 10, color: "8A919C", align: "right" },
});
pres.defineSlideMaster({
  title: "STATEMENT_TAN",
  background: { color: C.accent3 },
  objects: [
    { placeholder: { options: { name: "kicker", type: "body", x: 0.7, y: 0.95, w: 11.93, h: 0.35, fontSize: 13, bold: true, color: C.text1, charSpacing: 2.5, margin: 0, valign: "middle" }, text: "" } },
    { placeholder: { options: { name: "title", type: "title", align: "left", x: 0.7, y: 1.45, w: 11.93, h: 2.4, fontSize: 36, bold: true, color: C.text1, margin: 0, valign: "top" }, text: "" } },
  ],
  slideNumber: { x: 12.13, y: 7.02, w: 0.5, h: 0.28, fontSize: 10, color: "5E4A36", align: "right" },
});
pres.defineSlideMaster({
  title: "CLOSING_DARK",
  background: { color: C.text2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", align: "left", x: 0.9, y: 1.9, w: 11.5, h: 1.2, fontSize: 54, bold: true, color: C.background1, valign: "top", margin: 0 }, text: "" } },
  ],
});

// ---------- helpers ----------
const T = (s, text, o) => s.addText(text, Object.assign({ isTextBox: true, margin: 0, valign: "top", fontSize: 14, color: C.text1 }, o));
function card(s, x, y, w, h, o = {}) {
  const opts = { x, y, w, h, rectRadius: o.r ?? 0.08, fill: { color: o.fill ?? C.background1 }, objectName: o.name || "card" };
  if (o.line !== null) opts.line = { color: o.line ?? LINE, width: o.lw ?? 0.75 };
  if (o.fillT) opts.fill.transparency = o.fillT;
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, opts);
}
async function iconPng(name, hex) {
  let svg = RDS.renderToStaticMarkup(React.createElement(lu[name], { size: 256 }));
  svg = svg.replace(/currentColor/g, "#" + hex);
  if (!svg.includes("xmlns=")) svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"');
  const buf = await sharp(Buffer.from(svg)).resize(256, 256).png().toBuffer();
  return "image/png;base64," + buf.toString("base64");
}
function iconCircle(s, data, x, y, d, fill, name) {
  s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, objectName: name + " circle" });
  const p = d * 0.25;
  s.addImage({ data, x: x + p, y: y + p, w: d - 2 * p, h: d - 2 * p, altText: name, objectName: name + " icon" });
}
function numCircle(s, n, x, y, d, fill, color) {
  s.addText(String(n), { shape: pres.shapes.OVAL, x, y, w: d, h: d, fill: { color: fill }, color, fontSize: 16, bold: true, align: "center", valign: "middle", margin: 0, fontFace: NUM, objectName: "number " + n });
}
function pill(s, text, x, y, w, h, fill, color, o = {}) {
  s.addText(text, { shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: h / 2, x, y, w, h, fill: { color: fill }, color, fontSize: o.fontSize ?? 12, bold: true, align: "center", valign: "middle", margin: 0, charSpacing: o.cs ?? 1, fontFace: o.fontFace, objectName: o.name || "pill " + text });
}
function arrow(s, x1, y1, x2, y2, color, name) {
  s.addShape(pres.shapes.LINE, { x: x1, y: y1, w: x2 - x1, h: y2 - y1, line: { color, width: 1.75, endArrowType: "triangle" }, objectName: name || "arrow" });
}
const W = 13.333, X0 = 0.7, CW = 11.93;
const cols = (n, gap, x = X0, w = CW) => { const cw = (w - gap * (n - 1)) / n; return Array.from({ length: n }, (_, i) => ({ x: x + i * (cw + gap), w: cw })); };
const chartAxis = () => ({
  catAxisLabelColor: MUTED, valAxisLabelColor: MUTED, catAxisLabelFontSize: 12, valAxisLabelFontSize: 12,
  catAxisLabelFontFace: CHARTFONT, valAxisLabelFontFace: CHARTFONT,
  valGridLine: { color: LINE, size: 0.75 }, catGridLine: { style: "none" },
  catAxisLineShow: true, catAxisLineColor: "BDB6AA",
  showTitle: true, titleFontSize: 14, titleColor: HX.dk1, titleFontFace: CHARTFONT, titleBold: true,
  dataLabelFontFace: CHARTFONT, dataLabelFontSize: 12, dataLabelColor: HX.dk1,
  legendFontFace: CHARTFONT, legendFontSize: 12, legendColor: MUTED,
});

(async () => {
  const I = {};
  const need = [
    ["wrench", "LuWrench", "FFFFFF"], ["flask", "LuFlaskConical", "FFFFFF"], ["bulb", "LuLightbulb", HX.dk1], ["todo", "LuListTodo", "FFFFFF"],
    ["branch", "LuGitBranch", "FFFFFF"], ["lock", "LuLock", "FFFFFF"], ["scale", "LuScale", "FFFFFF"],
    ["scaleW", "LuScale", "FFFFFF"], ["equalW", "LuEqual", "FFFFFF"], ["shieldW", "LuShieldCheck", "FFFFFF"],
    ["bulbW", "LuLightbulb", "FFFFFF"], ["wrenchM", "LuWrench", HX.accent1],
    ["check", "LuCheck", HX.accent5], ["half", "LuCircleDashed", HX.accent2], ["empty", "LuCircle", GRAYBAR], ["equalT", "LuEqual", HX.accent2],
    ["fileW", "LuFileText", "FFFFFF"], ["msgW", "LuMessagesSquare", "FFFFFF"], ["usersW", "LuUsers", "FFFFFF"], ["layersW", "LuLayers", "FFFFFF"],
  ];
  for (const [k, n, c] of need) I[k] = await iconPng(n, c);

  // ===== 1. Title =====
  pres.addSection({ title: "Opening" });
  let s = pres.addSlide({ masterName: "TITLE_DARK", sectionTitle: "Opening" });
  T(s, "MID-PROJECT REVIEW  ·  AGENTIC CAPABILITY AND RELIABILITY  ·  FALL 2026", { x: 0.9, y: 0.95, w: 11.5, h: 0.35, fontSize: 13, bold: true, color: C.accent3, charSpacing: 2.5, valign: "middle" });
  s.addText("Learning What to Remember\nand When to Intervene in\nMulti-Agent Systems", { placeholder: "title" });
  T(s, "What we built, what two sealed tests showed, and what is left", { x: 0.9, y: 4.6, w: 11.5, h: 0.5, fontSize: 20, color: ONDARK });
  [["Ayush Verma", "av3334"], ["Arya Shidore", "as7870"], ["Sriya Rallabandi", "sr4326"]].forEach(([n, id], i) => {
    T(s, [{ text: n, options: { bold: true, fontSize: 16, color: C.background1, breakLine: true } }, { text: id, options: { fontSize: 13, color: ONDARK } }],
      { x: 0.9 + i * 2.6, y: 5.65, w: 2.4, h: 0.65 });
  });
  s.addNotes("Mid-project review. At the first review we were still setting MetaAgent up. Today: what we built, the results of two sealed held-out tests, and what we will do before the final report.");

  // ===== 2. Since the first review =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Opening" });
  s.addText("SUMMARY", { placeholder: "kicker" });
  s.addText("Since the first review", { placeholder: "title" });
  T(s, "At the first review we were still setting up MetaAgent. This is where the project stands now.", { x: X0, y: 1.68, w: CW, h: 0.4, fontSize: 16, color: MUTED });
  const sumCards = [
    ["wrench", "BUILT", "Replay plus memory","Checkpoint and replay on MetaAgent, requirement memory in PostgreSQL, a learned coordinator and a live prompt app."],
    ["flask", "TESTED", "Tested on unseen tasks", "Flights (69 and 150 tasks), restaurants (59), full trips (99), and 210 mixed requests with a new schema agent."],
    ["bulbW", "FOUND", "Memory halves the loss", "Memory plus a selective first action cut loss by about half in every domain; a schema agent added 12 points of valid plans."],
    ["todo", "LEFT", "Write-up and harder cases", "Report with passes 3–5, harder cases where learning can add value, and free-form messages."],
  ];
  cols(4, 0.3).forEach(({ x, w }, i) => {
    const [ic, lab, head, body] = sumCards[i];
    const dark = i === 2, y = 2.3, h = 4.4;
    card(s, x, y, w, h, dark ? { fill: C.text2, line: null, name: "summary card " + lab } : { name: "summary card " + lab });
    iconCircle(s, I[ic], x + 0.3, y + 0.3, 0.62, dark ? C.accent2 : C.text2, lab);
    T(s, lab, { x: x + 0.3, y: y + 1.17, w: w - 0.6, h: 0.3, fontSize: 12, bold: true, charSpacing: 2, color: dark ? C.accent3 : C.accent2 });
    T(s, head, { x: x + 0.3, y: y + 1.5, w: w - 0.6, h: 0.9, fontSize: 18, bold: true, fontFace: HEAD, color: dark ? C.background1 : C.text1 });
    T(s, body, { x: x + 0.3, y: y + 2.45, w: w - 0.6, h: 1.8, fontSize: 14, color: dark ? ONDARK : MUTED });
  });
  s.addNotes("One-slide summary. Built: the system on top of MetaAgent. Tested: two sealed held-out evaluations on unseen tasks. Found: memory plus a selective first action halves the loss against the existing team, in both tests. Left: write-up, harder cases where learning can add value, and free-form messages.");

  // ===== 3. Recap problem =====
  pres.addSection({ title: "Recap" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Recap" });
  s.addText("RECAP  ·  THE PROBLEM", { placeholder: "kicker" });
  s.addText("Same status, different needs", { placeholder: "title" });
  T(s, "Two travelers share Flight A ($400, lands 08:30), and the team's status reads “plan validated.” Then Flight A is cancelled.", { x: X0, y: 1.68, w: CW, h: 0.45, fontSize: 16, color: MUTED });
  const trav = [
    ["Maya", "“My budget is $500. I must arrive before 9 a.m.”", "Flight C ($450, 08:45)"],
    ["Leo", "“I can arrive before noon. I prefer Maya's flight, but if it changes, pick the cheapest valid one.”", "Flight B ($300, 10:00)"],
  ];
  cols(2, 0.3).forEach(({ x, w }, i) => {
    const [n, q, f] = trav[i], y = 2.3;
    card(s, x, y, w, 1.85, { name: "traveler " + n });
    T(s, n, { x: x + 0.3, y: y + 0.22, w: w - 0.6, h: 0.4, fontSize: 20, bold: true, fontFace: HEAD });
    T(s, q, { x: x + 0.3, y: y + 0.68, w: w - 0.6, h: 0.6, fontSize: 15, italic: true });
    T(s, [{ text: "Flight A cancelled → needs " }, { text: f, options: { bold: true } }], { x: x + 0.3, y: y + 1.35, w: w - 0.6, h: 0.35, fontSize: 15, color: C.text1 });
  });
  T(s, "Three common ways a team handles the history", { x: X0, y: 4.38, w: CW, h: 0.3, fontSize: 15, bold: true, color: C.accent1 });
  const appr = [["Keep everything", "Keeps the evidence, but context cost grows"], ["Compress", "Cheap, but can drop the distinction that decides the action"], ["Recheck everything", "Thorough, but repeats work that was still valid"]];
  cols(3, 0.3).forEach(({ x, w }, i) => {
    card(s, x, 4.75, w, 1.05, { fill: C.accent4, line: null, name: "approach " + appr[i][0] });
    T(s, appr[i][0], { x: x + 0.22, y: 4.88, w: w - 0.44, h: 0.3, fontSize: 16, bold: true });
    T(s, appr[i][1], { x: x + 0.22, y: 5.2, w: w - 0.44, h: 0.5, fontSize: 14, color: MUTED });
  });
  card(s, X0, 5.98, CW, 0.85, { fill: C.text2, line: null, name: "goal" });
  T(s, [{ text: "Our goal: decision-preserving memory. ", options: { bold: true } }, { text: "Keep just enough history to choose the right recovery action, without unnecessary retrieval or rework." }],
    { x: X0 + 0.3, y: 5.98, w: CW - 0.6, h: 0.85, fontSize: 16, color: C.background1, valign: "middle" });
  s.addNotes("Same example as the first review. Both travelers look identical in a status summary, but a cancellation needs a different response for each. Keeping everything is costly, compressing can lose the deciding detail, rechecking everything wastes work. Our goal is memory that keeps exactly the distinctions that decide the recovery action.");

  // ===== 4. Research question =====
  s = pres.addSlide({ masterName: "STATEMENT_TAN", sectionTitle: "Recap" });
  s.addText("RESEARCH QUESTION", { placeholder: "kicker" });
  s.addText("Under a fixed training budget, can selective replay help us learn compact memory and recovery policies more efficiently?", { placeholder: "title" });
  T(s, [{ text: "Compared with: ", options: { bold: true } }, { text: "passive collection, random replay and uncertainty-based replay." }], { x: X0, y: 4.0, w: CW, h: 0.4, fontSize: 18 });
  const qs = [["A", "Does replay selection learn more efficiently?", "Same budget and learner: passive, random, uncertainty, and ours."],
    ["B", "Is the deployed system useful?", "Against MetaAgent as-is, a full-history LLM, a living specification and dependency rules."]];
  cols(2, 0.3).forEach(({ x, w }, i) => {
    const [l, h1, b] = qs[i], y = 4.62;
    card(s, x, y, w, 1.78, { fill: C.background1, fillT: 45, line: null, name: "question " + l });
    numCircle(s, l, x + 0.28, y + 0.3, 0.55, C.text2, C.background1);
    T(s, h1, { x: x + 1.05, y: y + 0.27, w: w - 1.3, h: 0.62, fontSize: 18, bold: true });
    T(s, b, { x: x + 1.05, y: y + 0.98, w: w - 1.3, h: 0.65, fontSize: 14, color: "3A3328" });
  });
  T(s, "The results slides are marked A or B.", { x: X0, y: 6.62, w: 8, h: 0.3, fontSize: 12, color: "3A3328" });
  s.addNotes("Unchanged from the first review. We test two questions separately. A: at equal cost, does choosing replays by their effect on decisions learn better than passive, random or uncertainty selection? B: is the deployed memory-plus-coordinator system useful against practical baselines?");

  // ===== 5. Architecture =====
  pres.addSection({ title: "What we built" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "What we built" });
  s.addText("WHAT WE BUILT", { placeholder: "kicker" });
  s.addText("What we built on top of MetaAgent", { placeholder: "title" });
  T(s, [{ text: "At run time", options: { bold: true, color: C.accent1 } }, { text: "   outlined boxes are what we added", options: { color: MUTED, fontSize: 12 } }], { x: X0, y: 1.7, w: CW, h: 0.3, fontSize: 15 });
  const run = [["Users and sessions", "Requests and changes from several travelers, over several sessions", false],
    ["Memory in PostgreSQL", "Messages, typed requirements (how firm, what limit), 22 yes/no facts", true],
    ["Coordinator", "Picks one action: continue, retrieve + validate, or revise + validate", true],
    ["MetaAgent team", "Search → Planner → Verifier on gpt-4o-mini, kept fixed", false]];
  const off = [["Saved checkpoints", "JSON snapshot of each agent's messages and state", false],
    ["Replay selector", "Our method: picks replays expected to change decisions most per dollar", true],
    ["Run replays", "Restore, apply a change, try one action, run up to 8 handoffs", false],
    ["Learner", "Tree ensemble on the 22 facts, frozen into the coordinator", false]];
  const bc = cols(4, 0.5);
  const drawRow = (rows, y, fill, hiColor) => rows.forEach(([t, b, hi], i) => {
    const { x, w } = bc[i];
    card(s, x, y, w, 1.45, { fill, line: hi ? hiColor : (fill === C.background1 ? LINE : null), lw: hi ? 1.75 : 0.75, name: "box " + t });
    T(s, t, { x: x + 0.18, y: y + 0.15, w: w - 0.36, h: 0.3, fontSize: 15, bold: true });
    T(s, b, { x: x + 0.18, y: y + 0.5, w: w - 0.36, h: 0.85, fontSize: 14, color: MUTED });
    if (i < 3) arrow(s, x + w + 0.08, y + 0.725, bc[i + 1].x - 0.08, y + 0.725, HX.accent2, "arrow " + t);
  });
  drawRow(run, 2.05, C.background1, HX.accent1);
  T(s, "Offline learning", { x: X0, y: 3.75, w: CW, h: 0.3, fontSize: 15, bold: true, color: C.accent1 });
  drawRow(off, 4.1, C.accent4, HX.accent2);
  T(s, "↻  Outcomes feed the next selection. The final policy is frozen and deployed to the coordinator.", { x: X0, y: 5.66, w: CW, h: 0.3, fontSize: 13, color: C.accent1 });
  const fx = cols(2, 0.3);
  card(s, fx[0].x, 6.08, fx[0].w, 0.77, { name: "fixed vs learned" });
  T(s, [{ text: "Fixed: ", options: { bold: true } }, { text: "workers, tools and model.  " }, { text: "Learned: ", options: { bold: true } }, { text: "which facts to keep and which action to take. No LLM is fine-tuned." }],
    { x: fx[0].x + 0.2, y: 6.08, w: fx[0].w - 0.4, h: 0.77, fontSize: 14, valign: "middle" });
  card(s, fx[1].x, 6.08, fx[1].w, 0.77, { name: "hidden checker" });
  T(s, [{ text: "Hidden checker ", options: { bold: true } }, { text: "scores every plan. Agents see only their own flight tools (show_flights, check_plan)." }],
    { x: fx[1].x + 0.2, y: 6.08, w: fx[1].w - 0.4, h: 0.77, fontSize: 14, valign: "middle" });
  s.addNotes("The design from the first review, now built. At run time, messages go into PostgreSQL as typed requirement records: who said it, how firm it is, the limit, and which message it came from. From those we compute 22 yes/no facts. The coordinator picks one of three first actions, and the unchanged MetaAgent team (Search, Planner, Verifier on gpt-4o-mini) carries it out. Offline, we save checkpoints, replay them with each action, and train a small tree ensemble. A hidden checker scores plans; agents never see it.");

  // ===== 6. Live demo =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "What we built" });
  s.addText("WHAT WE BUILT  ·  LIVE DEMO", { placeholder: "kicker" });
  s.addText("Same delay, two different decisions", { placeholder: "title" });
  T(s, "From our live prompt app, run on 9–10 Nov. Ravi and Diego fly Denver → Seattle; then Ravi's flight is delayed to 20:40.", { x: X0, y: 1.68, w: CW, h: 0.4, fontSize: 16, color: MUTED });
  const cx = [{ x: X0, w: 2.5 }, { x: 3.45, w: 4.45 }, { x: 8.18, w: 4.45 }];
  pill(s, "Firm trip", cx[1].x, 2.3, cx[1].w, 0.46, C.text2, C.background1, { fontSize: 15, cs: 0.5 });
  pill(s, "Flexible trip", cx[2].x, 2.3, cx[2].w, 0.46, C.text2, C.background1, { fontSize: 15, cs: 0.5 });
  const grid = [
    ["Ravi said", "“I must land by 18:00, no exceptions.”", "“Try for 18:00. Anything up to 21:00 still works.”"],
    ["Stored in memory", "Limit 18:00, mandatory", "Limit 21:00; 18:00 is only a preference"],
    ["The update", "Delay to 20:40, past his limit", "Delay to 20:40, within his limit"],
    ["Decision", null, null],
    ["Cost of the decision", "$0.0027", "$0"],
  ];
  grid.forEach(([lab, a, b], r) => {
    const y = 2.92 + r * 0.64;
    s.addShape(pres.shapes.LINE, { x: X0, y, w: CW, h: 0, line: { color: LINE, width: 1 }, objectName: "row rule " + r });
    T(s, lab, { x: cx[0].x, y, w: cx[0].w, h: 0.64, fontSize: 14, bold: true, color: MUTED, valign: "middle" });
    if (a !== null) {
      T(s, a, { x: cx[1].x + 0.15, y, w: cx[1].w - 0.3, h: 0.64, fontSize: 15, valign: "middle", italic: r === 0 });
      T(s, b, { x: cx[2].x + 0.15, y, w: cx[2].w - 0.3, h: 0.64, fontSize: 15, valign: "middle", italic: r === 0 });
    } else {
      pill(s, "revise_validate", cx[1].x + 0.15, y + 0.13, 1.85, 0.38, C.accent6, C.background1, { fontSize: 13, cs: 0 });
      T(s, "rebooked, lands 08:32", { x: cx[1].x + 2.15, y, w: 2.25, h: 0.64, fontSize: 15, valign: "middle" });
      pill(s, "continue", cx[2].x + 0.15, y + 0.13, 1.2, 0.38, C.accent5, C.background1, { fontSize: 13, cs: 0 });
      T(s, "plan kept, no work done", { x: cx[2].x + 1.5, y, w: 2.8, h: 0.64, fontSize: 15, valign: "middle" });
    }
  });
  card(s, X0, 6.2, CW, 0.66, { fill: C.accent4, line: null, name: "demo takeaway" });
  iconCircle(s, I.bulbW, X0 + 0.2, 6.305, 0.45, C.accent1, "takeaway");
  T(s, "A summary that only says “Ravi is booked” cannot tell these trips apart. Memory that keeps how firm each limit is can.", { x: X0 + 0.85, y: 6.2, w: CW - 1.05, h: 0.66, fontSize: 15, valign: "middle" });
  s.addNotes("This is a real run of our live app (midterm.md, sections 2a-2c). Same route, same delay to 20:40. In the firm trip the delay breaks Ravi's mandatory 18:00 limit, so the trained coordinator chose revise_validate and rebooked him. In the flexible trip 18:00 is only a preference and his limit is 21:00, so it chose continue, at zero cost. Both decisions are stored in PostgreSQL. Optional: run it live with python -m recover.app chat.");

  // ===== 7. Early checks =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "What we built" });
  s.addText("WHAT WE BUILT  ·  EARLY CHECKS", { placeholder: "kicker" });
  s.addText("The early checks, answered", { placeholder: "title" });
  T(s, "Our first review listed three things to check early. All three hold.", { x: X0, y: 1.68, w: CW, h: 0.4, fontSize: 16, color: MUTED });
  const checks = [
    ["Can runs be restored faithfully?", "100%", "of restored runs gave valid plans. Every replay restores a saved checkpoint and continues from it."],
    ["Can the workers solve the tasks?", "100%", "valid initial plans. After a change, retrieve and revise replays finished 95.7% and 96.8% of the time."],
    ["Does the best first action differ?", "54%", "of changes leave the plan valid, so always acting wastes work, while always continuing fails the other 46%."],
  ];
  cols(3, 0.3).forEach(({ x, w }, i) => {
    const [q, n, l] = checks[i], y = 2.3;
    card(s, x, y, w, 3.35, { name: "check " + (i + 1) });
    T(s, q, { x: x + 0.3, y: y + 0.3, w: w - 0.6, h: 0.7, fontSize: 17, bold: true, fontFace: HEAD });
    T(s, n, { x: x + 0.3, y: y + 1.05, w: w - 0.6, h: 0.95, fontSize: 54, bold: true, fontFace: NUM, color: C.accent1, valign: "middle" });
    T(s, l, { x: x + 0.3, y: y + 2.1, w: w - 0.6, h: 1.35, fontSize: 14, color: MUTED });
  });
  card(s, X0, 5.95, CW, 0.78, { fill: C.accent4, line: null, name: "also built" });
  s.addImage({ data: I.wrenchM, x: X0 + 0.25, y: 6.17, w: 0.34, h: 0.34, altText: "tools", objectName: "also built icon" });
  T(s, [{ text: "Also built: ", options: { bold: true } }, { text: "MetaAgent fixes (configurable model, tolerant handoffs, exact code extraction), a cost ledger with a hard cap, freeze-and-seal scripts, 107 offline tests." }],
    { x: X0 + 0.8, y: 5.95, w: CW - 1.0, h: 0.78, fontSize: 14, valign: "middle" });
  s.addNotes("The first review promised three early checks. Restoring: 100% of restored runs produced valid plans (second-pass gate). Solving: 100% valid initial plans; retrieve and revise replays finished 95.7% and 96.8% (gate threshold 95%). Does the action matter: in the third pass 54% of changes leave the plan valid, so always acting wastes work, and always continuing fails 46% of the time. The oracle is 0.171 J better than the best fixed action. To get here we also had to fix MetaAgent itself: it was hard-wired to Azure, mis-parsed state handoffs from gpt-4o-mini and truncated generated code.");

  // ===== 8. Protocol =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "What we built" });
  s.addText("EVALUATION PROTOCOL", { placeholder: "kicker" });
  s.addText("Five passes on unseen data", { placeholder: "title" });
  const tl = [
    ["PASS 1", "Development run", "80 tasks; tuned encoder and replay, then retired.", C.text2],
    ["PASS 2 · 4 NOV", "First sealed test", "69 unseen flight tasks, 251 changes.", C.text2],
    ["REVIEW · 6 NOV", "Post-seal review", "Tightened the protocol for pass 3.", C.accent3],
    ["PASS 3 · 16 NOV", "Fresh held-out test", "150 unseen routes from the 3.8M-row database, 538 changes.", C.text2],
    ["PASSES 4–5 · 25–26 NOV", "Beyond flights", "Restaurants and full trips (158 tasks), then 210 mixed requests.", C.accent2],
  ];
  const tc = cols(5, 0.2);
  s.addShape(pres.shapes.LINE, { x: tc[0].x + tc[0].w / 2, y: 2.5, w: tc[4].x - tc[0].x, h: 0, line: { color: "C9C2B6", width: 2 }, objectName: "timeline" });
  tl.forEach(([lab, t, b, nodeFill], i) => {
    const { x, w } = tc[i], cxm = x + w / 2;
    T(s, lab, { x, y: 1.8, w, h: 0.3, fontSize: 11, bold: true, color: C.accent2, charSpacing: 1, align: "center", valign: "middle" });
    s.addShape(pres.shapes.OVAL, { x: cxm - 0.18, y: 2.32, w: 0.36, h: 0.36, fill: { color: nodeFill }, line: { color: HX.lt2, width: 2 }, objectName: "node " + lab });
    card(s, x, 2.92, w, 1.95, { name: "pass card " + lab });
    T(s, t, { x: x + 0.18, y: 3.08, w: w - 0.36, h: 0.35, fontSize: 15, bold: true });
    T(s, b, { x: x + 0.18, y: 3.48, w: w - 0.36, h: 1.3, fontSize: 14, color: MUTED });
  });
  const rules = [["branch", "Grouped by route", "Train and test never share a route, so every test trip is unseen."],
    ["lock", "Freeze, then seal", "Code and decisions are hashed first; the final analysis runs once."],
    ["scale", "One loss: J", "J = failure + 0.25 × relative cost. Success and cost are also reported."]];
  cols(3, 0.3).forEach(({ x, w }, i) => {
    const [ic, t, b] = rules[i], y = 5.12;
    card(s, x, y, w, 1.6, { fill: C.accent4, line: null, name: "rule " + t });
    iconCircle(s, I[ic], x + 0.22, y + 0.22, 0.5, C.text2, t);
    T(s, t, { x: x + 0.88, y: y + 0.22, w: w - 1.1, h: 0.5, fontSize: 16, bold: true, valign: "middle" });
    T(s, b, { x: x + 0.22, y: y + 0.85, w: w - 0.44, h: 0.62, fontSize: 14, color: MUTED });
  });
  s.addNotes("Every number we report comes from a frozen, sealed analysis. Pass 1 was development, and its test tasks were retired. Pass 2 was the first sealed test (4 Nov). Our own review two days later tightened the protocol, and pass 3 (sealed 16 Nov) ran on 150 + 150 new routes from the 3.8M-row TravelPlanner sandbox database that no TravelPlanner query uses. Splits are grouped by route. The loss is J = 1 - success + 0.25 x cost / median run cost. Pass 4 (25 Nov) took the same method to two new TravelPlanner domains, restaurants only and flight + hotel + restaurant, on fresh routes and cities; its code was frozen before the test split ran, but it was not pre-registered. LLM spend: $21.62 recorded for passes 1-2, $14.00 for pass 3, $20.98 for pass 4.");

  // ===== 9. Pass 2 =====
  pres.addSection({ title: "Results" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("QUESTION B  ·  PASS 2, SEALED 4 NOV", { placeholder: "kicker" });
  s.addText("Selective recovery halves the loss", { placeholder: "title" });
  T(s, "251 changes from 69 unseen tasks. Same agents; our system adds memory and a learned coordinator.", { x: X0, y: 1.68, w: CW, h: 0.4, fontSize: 16, color: MUTED });
  const st2 = [["−54%", "loss J against the existing team: 0.453 → 0.207"], ["−57%", "recovery cost: 1.56 → 0.67 planning runs per change"], ["+2.5 pts", "valid plans after a change: 93.6% → 96.1%"]];
  st2.forEach(([n, l], i) => {
    const y = 2.3 + i * 1.12;
    T(s, n, { x: X0, y, w: 2.3, h: 0.95, fontSize: 44, bold: true, fontFace: NUM, color: C.accent1, valign: "middle" });
    T(s, l, { x: X0 + 2.4, y, w: 2.65, h: 0.95, fontSize: 15, valign: "middle" });
  });
  T(s, [{ text: "Stronger baselines also lost: ", options: { bold: true } }, { text: "full-history LLM 0.286, living spec 0.289, always retrieve 0.326. Oracle 0.176." }],
    { x: X0, y: 5.75, w: 5.0, h: 0.9, fontSize: 14, color: MUTED });
  card(s, 5.95, 2.25, 6.68, 4.1, { name: "probe chart card" });
  s.addChart(pres.charts.BAR, [
    { name: "Plan broke (should act)", labels: ["Oracle", "Learned (ours)", "Full-history LLM", "Living-spec LLM"], values: [95, 100, 78, 84] },
    { name: "Plan still valid (should not act)", labels: ["Oracle", "Learned (ours)", "Full-history LLM", "Living-spec LLM"], values: [0, 0, 34, 53] },
  ], Object.assign(chartAxis(), {
    x: 6.1, y: 2.35, w: 6.38, h: 3.9, barDir: "col", barGrouping: "clustered", barGapWidthPct: 70,
    chartColors: [HX.dk1, HX.accent3], title: "How often each system intervened on probes (%)",
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0", valAxisHidden: true, valAxisMinVal: 0, valAxisMaxVal: 115,
    valGridLine: { style: "none" }, showLegend: true, legendPos: "b", catAxisLabelFontSize: 12, objectName: "probe chart",
  }));
  T(s, "Probes change only the deciding fact: 37 strict histories where the plan broke, 53 flexible ones where it still held.", { x: 5.95, y: 6.43, w: 6.68, h: 0.45, fontSize: 12, color: MUTED });
  s.addNotes("First sealed test. Against the unmodified MetaAgent workflow, our system cut loss J by 54% (difference -0.246 [-0.305, -0.191]), cut recovery cost by 57% and raised valid plans 2.5 points. It also beat the full-history and living-spec LLM coordinators and always-retrieve. The chart is the key mechanism: on probes that vary only the deciding fact, it acted on every broken plan and never on a still-valid one; the full-history LLM acted on 78% and 34%.");

  // ===== 10. Review =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("POST-SEAL REVIEW  ·  6 NOV", { placeholder: "kicker" });
  s.addText("Our review made the test stronger", { placeholder: "title" });
  T(s, "Before claiming results, we audited pass 2 ourselves and tightened the protocol.", { x: X0, y: 1.68, w: CW, h: 0.4, fontSize: 16, color: MUTED });
  const rev = [["scaleW", "Equal spend for every strategy", "Decision-aware passed its pass-2 test (−0.0163 [−0.0200, −0.0124]) but bought more labels. Pass 3 gives every strategy the same dollars."],
    ["equalW", "A strong rule baseline", "Five yes/no facts over memory matched the learned controller on all 251 changes, so pass 3 declared that rule up front."],
    ["shieldW", "Three setup fixes", "Variant names removed from file paths, LLM coordinators shown the booked flights, and the checker sealed off from agent code."]];
  cols(3, 0.3).forEach(({ x, w }, i) => {
    const [ic, t, b] = rev[i], y = 2.3;
    card(s, x, y, w, 3.05, { name: "review " + (i + 1) });
    iconCircle(s, I[ic], x + 0.3, y + 0.3, 0.6, C.accent1, t);
    T(s, t, { x: x + 0.3, y: y + 1.1, w: w - 0.6, h: 0.65, fontSize: 17, bold: true, fontFace: HEAD });
    T(s, b, { x: x + 0.3, y: y + 1.82, w: w - 0.6, h: 1.15, fontSize: 14, color: MUTED });
  });
  card(s, X0, 5.6, CW, 1.25, { fill: C.text2, line: null, name: "what pass 3 changed" });
  T(s, "WHAT PASS 3 CHANGED", { x: X0 + 0.3, y: 5.78, w: CW - 0.6, h: 0.28, fontSize: 12, bold: true, charSpacing: 2, color: C.accent3 });
  T(s, "Equal dollars for every strategy  ·  cost predicted, not observed  ·  the rule declared up front as a baseline  ·  setup fixed  ·  readiness audit passed 9 of 9  ·  capped pilot before the paid run",
    { x: X0 + 0.3, y: 6.1, w: CW - 0.6, h: 0.65, fontSize: 15, color: C.background1 });
  s.addNotes("Before claiming results we audited pass 2 ourselves (Ayush led this). One: decision-aware acquisition passed its preregistered test, but at the 5% budget it bought 202 labels against random's 73, so pass 3 gives every strategy the same dollars. Two: a five-fact rule over memory matched the learned controller on all 251 changes, so pass 3 declared that rule up front as a baseline. Three: we fixed three setup issues. Pass 3 then passed a 9-check readiness audit before any paid run.");

  // ===== 11. Pass 3 acquisition =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("QUESTION A  ·  PASS 3, SEALED 16 NOV", { placeholder: "kicker" });
  s.addText("A fair test of replay selection", { placeholder: "title" });
  card(s, X0, 1.75, 7.45, 4.65, { name: "acquisition chart card" });
  const spend = ["$0.21", "$0.41", "$0.82", "$1.44", "$2.06", "$3.09"];
  s.addChart(pres.charts.LINE, [
    { name: "Decision-aware (ours)", labels: spend, values: [0.253, 0.248, 0.244, 0.246, 0.239, 0.240] },
    { name: "Random", labels: spend, values: [0.262, 0.248, 0.241, 0.239, 0.244, 0.242] },
    { name: "Uncertainty", labels: spend, values: [0.254, 0.264, 0.274, 0.263, 0.261, 0.232] },
    { name: "Cost-weighted random", labels: spend, values: [0.270, 0.272, 0.251, 0.244, 0.248, 0.239] },
    { name: "Passive", labels: spend, values: [0.348, 0.322, 0.327, 0.231, 0.218, 0.230] },
  ], Object.assign(chartAxis(), {
    x: 0.85, y: 1.85, w: 7.15, h: 4.45, chartColors: [HX.accent2, HX.dk1, "7FA7C6", "A3A9B2", "D9BE98"],
    lineSize: 2.25, lineDataSymbol: "circle", lineDataSymbolSize: 7,
    title: "Held-out loss J vs acquisition spend (mean of 20 seeds)", showLegend: true, legendPos: "b",
    valAxisMinVal: 0.2, valAxisMaxVal: 0.36, valAxisMajorUnit: 0.04, valAxisLabelFormatCode: "0.00",
    showValAxisTitle: true, valAxisTitle: "J (lower is better)", valAxisTitleFontSize: 12, valAxisTitleColor: MUTED, valAxisTitleFontFace: CHARTFONT,
    objectName: "acquisition chart",
  }));
  T(s, "Model-argmin policy, 150 final tasks. Spend includes seed data and selection overhead.", { x: X0, y: 6.48, w: 7.45, h: 0.35, fontSize: 12, color: MUTED });
  card(s, 8.45, 1.75, 4.18, 2.45, { fill: C.text2, line: null, name: "primary result" });
  T(s, "PRIMARY RESULT", { x: 8.75, y: 1.95, w: 3.6, h: 0.28, fontSize: 12, bold: true, charSpacing: 2, color: C.accent3 });
  T(s, "−0.0010", { x: 8.75, y: 2.25, w: 3.6, h: 0.75, fontSize: 44, bold: true, fontFace: NUM, color: C.background1, valign: "middle" });
  T(s, "95% interval [−0.0108, +0.0088]", { x: 8.75, y: 3.02, w: 3.6, h: 0.32, fontSize: 15, color: ONDARK });
  T(s, "Decision-aware matched random within about ±0.01 J at equal cost.", { x: 8.75, y: 3.4, w: 3.6, h: 0.65, fontSize: 14, color: C.background1 });
  T(s, [
    { text: "Beat two baselines. ", options: { bold: true, bullet: { indent: 14 } } },
    { text: "Decision-aware beat passive (−0.034) and uncertainty sampling (−0.013) at equal cost (exploratory).", options: { breakLine: true } },
    { text: "Fair comparison. ", options: { bold: true, bullet: { indent: 14 } } },
    { text: "Every strategy spent the same dollars at each budget, from $0.21 to $3.09.", options: { breakLine: true } },
    { text: "Forecast in advance. ", options: { bold: true, bullet: { indent: 14 } } },
    { text: "Our $1.63 pilot predicted this outcome before the paid run, so the protocol worked as designed." },
  ], { x: 8.45, y: 4.42, w: 4.18, h: 2.45, fontSize: 14, color: C.text1, paraSpaceAfter: 8 });
  s.addNotes("This answers question A with a clean, equal-cost test. Every strategy spends the same dollars, and cost-aware scorers use predicted cost. Decision-aware selection matched random: the preregistered difference is -0.0010 with a 95% interval from -0.0108 to +0.0088, so no measurable difference. It beat passive (-0.034) and uncertainty sampling (-0.013); those comparisons are exploratory. Our capped pilot forecast this before the paid run, which shows the protocol worked. If asked directly: the preregistered hypothesis was not supported, most likely because these decisions need only a few stored facts (next slides).");

  // ===== 12. Pass 3 systems =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("QUESTION B  ·  PASS 3, SEALED 16 NOV", { placeholder: "kicker" });
  s.addText("On new routes, memory-based recovery wins", { placeholder: "title" });
  card(s, X0, 1.75, 7.2, 4.45, { name: "systems chart card" });
  const sys = [["Oracle (reference)", 0.192, LIGHTGRAY], ["Dependency rule", 0.212, HX.accent2], ["Learned compact", 0.266, HX.accent1], ["Living-spec LLM", 0.276, GRAYBAR],
    ["Full-history LLM", 0.279, GRAYBAR], ["Learned flat", 0.292, HX.accent1], ["Always retrieve", 0.363, GRAYBAR], ["Existing team", 0.403, GRAYBAR]];
  s.addChart(pres.charts.BAR, [{ name: "J", labels: sys.map((r) => r[0]), values: sys.map((r) => r[1]) }], Object.assign(chartAxis(), {
    x: 0.85, y: 1.85, w: 6.9, h: 4.25, barDir: "bar", chartColors: sys.map((r) => r[2]), barGapWidthPct: 45,
    title: "Held-out loss J by system (538 changes, 150 tasks)", showLegend: false, showValue: true, dataLabelPosition: "outEnd",
    dataLabelFormatCode: "0.000", valAxisHidden: true, valAxisMinVal: 0, valAxisMaxVal: 0.48, valGridLine: { style: "none" },
    catAxisOrientation: "maxMin", catAxisLabelFontSize: 13, catAxisLabelColor: HX.dk1, objectName: "systems chart",
  }));
  const leg = [[HX.accent2, "Rule on memory"], [HX.accent1, "Learned from replays"], [GRAYBAR, "Baselines"], [LIGHTGRAY, "Reference"]];
  let lx = X0 + 0.1;
  leg.forEach(([c, t]) => {
    s.addShape(pres.shapes.RECTANGLE, { x: lx, y: 6.37, w: 0.16, h: 0.16, fill: { color: c }, objectName: "legend " + t });
    T(s, t, { x: lx + 0.24, y: 6.3, w: 1.75, h: 0.3, fontSize: 12, color: MUTED, valign: "middle" });
    lx += t.length > 12 ? 2.05 : 1.5;
  });
  const st3 = [["−0.192", "loss J vs the existing team [−0.223, −0.163]"], ["+4.1 pts", "valid plans, 92.6% → 96.7% [+2.0, +6.4]"], ["−46%", "cost per change, $0.00202 → $0.00109"]];
  st3.forEach(([n, l], i) => {
    const y = 1.78 + i * 0.92;
    T(s, n, { x: 8.2, y, w: 2.0, h: 0.8, fontSize: 30, bold: true, fontFace: NUM, color: C.accent1, valign: "middle" });
    T(s, l, { x: 10.25, y, w: 2.38, h: 0.8, fontSize: 14, valign: "middle" });
  });
  card(s, 8.2, 4.6, 4.43, 2.26, { fill: C.accent4, line: null, name: "rule note" });
  T(s, [
    { text: "Learned flat matched the rule's success ", options: { bold: true } },
    { text: "(96.7%), at a slightly higher cost per change (7% vs 0.2% unneeded interventions).", options: { breakLine: true } },
    { text: " ", options: { fontSize: 6, breakLine: true } },
    { text: "The rule, declared before the run: ", options: { bold: true } },
    { text: "revise when a change hits the booked plan and cancels it, breaks a hard limit or meets a memory gap; otherwise continue." },
  ], { x: 8.4, y: 4.75, w: 4.03, h: 2.0, fontSize: 14 });
  s.addNotes("Question B on unseen routes. Memory-based recovery wins again: the dependency rule, which reads our memory, improves J by 0.192 over the existing team, with 4.1 more points of valid plans and 46% lower cost, and it beats both LLM coordinators and always-retrieve. It is within 0.020 J of the cross-fit oracle. Learned flat reaches the same success but spends about $0.0005 more per change (J 0.080 higher). Cost here is USD per change, unlike planning runs in pass 2.");

  // ===== 12b. Pass 4: new domains =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("QUESTION B  ·  PASS 4, TWO NEW DOMAINS (25 NOV)", { placeholder: "kicker" });
  s.addText("Memory works beyond flights", { placeholder: "title" });
  card(s, X0, 1.75, 7.2, 4.45, { name: "pass 4 chart card" });
  const p4cats = ["Oracle (reference)", "Rule on memory", "Learned", "Full-history LLM", "Always retrieve"];
  s.addChart(pres.charts.BAR, [
    { name: "Restaurants only", labels: p4cats, values: [96.0, 92.0, 88.7, 39.1, 8.0] },
    { name: "Flight + hotel + restaurant", labels: p4cats, values: [98.6, 94.6, 82.9, 36.2, 4.8] },
  ], Object.assign(chartAxis(), {
    x: 0.85, y: 1.85, w: 6.9, h: 4.25, barDir: "col", barGrouping: "clustered", barGapWidthPct: 60,
    chartColors: [HX.accent3, HX.dk1], title: "Decision accuracy on unseen tasks (%)",
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0", dataLabelFontSize: 11, valAxisHidden: true,
    valAxisMinVal: 0, valAxisMaxVal: 112, valGridLine: { style: "none" }, showLegend: true, legendPos: "b",
    catAxisLabelFontSize: 11, objectName: "pass 4 chart",
  }));
  const st4 = [["−0.27", "loss J against the existing team, in both new domains"],
    ["100%", "intervention accuracy for the rule: it acts exactly when a plan breaks"],
    ["+7.1 / +4.0", "points of task success over the existing team (restaurants / trips)"]];
  st4.forEach(([n, l], i) => {
    const y = 1.78 + i * 0.92;
    T(s, n, { x: 8.2, y, w: 2.05, h: 0.8, fontSize: 28, bold: true, fontFace: NUM, color: C.accent1, valign: "middle" });
    T(s, l, { x: 10.3, y, w: 2.33, h: 0.8, fontSize: 13, valign: "middle" });
  });
  card(s, 8.2, 4.6, 4.43, 2.26, { fill: C.accent4, line: null, name: "pass 4 note" });
  T(s, [
    { text: "Same method, new data. ", options: { bold: true } },
    { text: "Real TravelPlanner restaurant, hotel and flight tables; 59 unseen cities and 99 unseen routes; frozen before testing.", options: { breakLine: true } },
    { text: " ", options: { fontSize: 6, breakLine: true } },
    { text: "Learned coordinator: ", options: { bold: true } },
    { text: "strong on frequent changes; rare ones (cancellations, cuisine) need more training data." },
  ], { x: 8.4, y: 4.75, w: 4.03, h: 2.0, fontSize: 14 });
  s.addNotes("Pass 4 took the same agents, memory, replay and coordinators to two new TravelPlanner domains: restaurants only (59 unseen cities, 327 test changes) and flight + hotel + restaurant trips (99 unseen routes, 497 test changes). In trips each traveler's budget covers the whole trip, so a hotel price rise can break a limit stated about the total. The rule on memory reached 92% and 95% decision accuracy, acted exactly when a plan broke (100% intervention accuracy), and cut loss by 0.27 against the existing team in both domains [dinner -0.330 to -0.222; trip -0.309 to -0.245], with 7.1 and 4.0 more points of task success at less than half the cost. The learned coordinator reached 89% and 83%: it matches the rule on frequent changes but misses rare ones such as cancellations and cuisine changes. Replay selection, tested fairly again: decision-aware beat random and uncertainty sampling, but against cost-weighted random, which buys as many cheap labels, it tied for restaurants and was worse for trips, so the gain came from cheaper labels. Spend $20.98.");

  // ===== 12c. Pass 5: schema agent =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("APPROACH 3  ·  PASS 5, MIXED REQUESTS (26 NOV)", { placeholder: "kicker" });
  s.addText("A schema agent reads each request first", { placeholder: "title" });
  card(s, X0, 1.75, 7.2, 4.45, { name: "pass 5 chart card" });
  const p5cats = ["Flight", "Hotel", "Dinner", "Flight + hotel", "Flight + dinner", "Hotel + dinner", "All three"];
  s.addChart(pres.charts.BAR, [
    { name: "Fixed schema (coordinator only)", labels: p5cats, values: [86.7, 73.3, 90.0, 93.3, 96.7, 43.3, 93.3] },
    { name: "Schema agent + coordinator", labels: p5cats, values: [86.7, 90.0, 90.0, 100, 96.7, 100, 96.7] },
  ], Object.assign(chartAxis(), {
    x: 0.85, y: 1.85, w: 6.9, h: 4.25, barDir: "col", barGrouping: "clustered", barGapWidthPct: 55,
    chartColors: [GRAYBAR, HX.accent2], title: "Valid initial plans by request type (%)",
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0", dataLabelFontSize: 10, valAxisHidden: true,
    valAxisMinVal: 0, valAxisMaxVal: 115, valGridLine: { style: "none" }, showLegend: true, legendPos: "b",
    catAxisLabelFontSize: 10, objectName: "pass 5 chart",
  }));
  const st5 = [["+11.9 pts", "valid initial plans overall: 82.4% → 94.3%"],
    ["+11.3 pts", "end-to-end success: 77.4% → 88.7%"],
    ["98%", "requests where the schema agent picked exactly the right parts"]];
  st5.forEach(([n, l], i) => {
    const y = 1.78 + i * 0.92;
    T(s, n, { x: 8.2, y, w: 2.05, h: 0.8, fontSize: 28, bold: true, fontFace: NUM, color: C.accent1, valign: "middle" });
    T(s, l, { x: 10.3, y, w: 2.33, h: 0.8, fontSize: 13, valign: "middle" });
  });
  card(s, 8.2, 4.6, 4.43, 2.26, { fill: C.accent4, line: null, name: "pass 5 note" });
  T(s, [
    { text: "Same coordinator, same recovery: ", options: { bold: true } },
    { text: "93.2% recovery success in both; 13% lower setup cost with the schema agent.", options: { breakLine: true } },
    { text: " ", options: { fontSize: 6, breakLine: true } },
    { text: "Biggest gain: ", options: { bold: true } },
    { text: "hotel + dinner, 43% → 100%. Weak spot: hotel-only recovery." },
  ], { x: 8.4, y: 4.75, w: 4.03, h: 2.0, fontSize: 14 });
  s.addNotes("Pass 5 asks whether one system can handle any mix of flight, hotel and dinner. Both systems got the same 210 requests (7 types x 30, unseen routes). The fixed system is one generic team with a fixed schema covering all parts; its agents decide what to book. The schema system adds a Schema Agent that reads the conversation and writes the parts and fields; the team prompts, tools and memory encoder are generated from it. Same tools, same rule coordinator. Valid initial plans rose from 82.4% to 94.3% (+11.9 points [+6.7, +17.6]); end-to-end success from 77.4% to 88.7% (+11.3 [+6.2, +17.1]); missed parts fell from 14.8% to 4.3%; setup cost fell 13%; planning time was the same. The Schema Agent named exactly the right parts in 98% of requests. Recovery itself is unchanged (93.2% success, 92.8% decision accuracy in both), as expected with the same memory and coordinator. Weak spot: hotel-only recovery, where its Planner sometimes recomputed the hotel cost without splitting it and stalled. Pass 5 was a paired comparison, not frozen in advance; three pilot artifacts were fixed for both systems and a tool crash led to a full rerun of the schema system.");

  // ===== 12d. Three approaches compared =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("THREE APPROACHES", { placeholder: "kicker" });
  s.addText("Three approaches, side by side", { placeholder: "title" });
  const ax = [{ x: X0, w: 2.55 }, { x: 3.35, w: 3.0 }, { x: 6.45, w: 3.0 }, { x: 9.55, w: 3.08 }];
  [["1 · Flights only", C.text2], ["2 · Fixed multi-part teams", C.text2], ["3 · Schema agent", C.accent2]].forEach(([t, f], i) => {
    pill(s, t, ax[i + 1].x, 1.8, ax[i + 1].w, 0.46, f, C.background1, { fontSize: 14, cs: 0.3 });
  });
  const arows = [
    ["Requests handled", "Flights", "Restaurants ; full trips", "Any mix (7 types), one system"],
    ["Valid initial plan", "99.3%", "99.2% ; 94.0%", "94.3%"],
    ["Recovery success", "96.7%", "99.9% ; 95.1%", "93.2%"],
    ["Decision accuracy", "probes 100% / 0%", "92.0% ; 94.6%", "92.8%"],
    ["Recovery loss J", "0.212", "0.171 ; 0.149", "0.195"],
    ["End-to-end success", "—", "99.0% ; 89.3%", "88.7%"],
    ["Gain over baseline", "−0.19 J vs original team", "−0.27 ; −0.28 J vs original team", "+11.9 pts valid vs fixed schema"],
  ];
  arows.forEach((r, k) => {
    const y = 2.4 + k * 0.55;
    s.addShape(pres.shapes.LINE, { x: X0, y, w: CW, h: 0, line: { color: LINE, width: 1 }, objectName: "approach rule " + k });
    T(s, r[0], { x: ax[0].x, y, w: ax[0].w, h: 0.55, fontSize: 14, bold: true, color: MUTED, valign: "middle" });
    for (let c = 1; c <= 3; c++) {
      T(s, r[c], { x: ax[c].x + 0.12, y, w: ax[c].w - 0.24, h: 0.55, fontSize: 14, valign: "middle", align: "center",
                   bold: c === 3 && k > 0 && k < 6 ? false : false });
    }
  });
  T(s, "Approach 1 = pass 3 (pass 2 where pass 3 was not recomputed). Approach 2 = restaurants ; trips. Different domains, so not one controlled experiment.",
    { x: X0, y: 6.38, w: CW, h: 0.45, fontSize: 12, color: MUTED });
  s.addNotes("One table across the three approaches, always for our system (memory plus the rule coordinator) on unseen data. Approach 1, flights only: 96.7% recovery success and loss 0.212, 0.19 J better than the original team. Approach 2, fixed teams for restaurants and full trips: 92-95% decision accuracy, 95-99.9% recovery success, about 0.27 J better than the original team. Approach 3, a schema agent: one system handles all 7 request types with 94.3% valid initial plans and 88.7% end-to-end success, about the same as the dedicated trip team (94.0%, 89.3%), and 11.9 points more valid plans than a fixed-schema system. The domains differ, so this is a comparison of designs, not one controlled experiment.");

  // ===== 13. What we learned =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
  s.addText("WHAT WE LEARNED", { placeholder: "kicker" });
  s.addText("Memory is the key lever", { placeholder: "title" });
  const lessons = [
    ["Memory drives the gain", "Knowing how firm each requirement is lets the team skip work when a change cannot matter. It held in every test: flights, restaurants, and flight + hotel + restaurant trips."],
    ["Cost falls by about half", "Valid plans rose 2.5 to 7.1 points while cost per change fell 46 to 71%, across all four tests."],
    ["Memory makes decisions simple", "With the right facts stored, the action follows directly: a rule over memory sits just 0.020 J from the oracle."],
    ["A clear answer to question A", "At equal cost it matched random on flights. In the new domains its edge over random came from buying cheaper labels, as a fair control showed."],
  ];
  const lc = cols(2, 0.3);
  lessons.forEach(([h1, b], i) => {
    const { x, w } = lc[i % 2], y = 1.85 + Math.floor(i / 2) * 2.55;
    card(s, x, y, w, 2.3, { name: "lesson " + (i + 1) });
    numCircle(s, i + 1, x + 0.3, y + 0.3, 0.55, i < 2 ? C.text2 : C.accent2, C.background1);
    T(s, h1, { x: x + 1.1, y: y + 0.3, w: w - 1.4, h: 0.55, fontSize: 18, bold: true, fontFace: HEAD, valign: "middle" });
    T(s, b, { x: x + 1.1, y: y + 0.98, w: w - 1.4, h: 1.2, fontSize: 14, color: MUTED });
  });
  s.addNotes("Four takeaways. One: memory that keeps how firm each requirement is drives the gain, in every test including the two new domains. Two: cost falls by about half while success also rises; in pass 2, if cost barely mattered (lambda below 0.023), always re-validating would win, so the benefit is efficiency. Three: with the right facts stored, the action follows directly, so a rule over memory is near the oracle. Four: at equal cost, decision-aware replay matched random and beat passive and uncertainty sampling, which our pilot forecast.");

  // ===== 14. Progress =====
  pres.addSection({ title: "What is left" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "What is left" });
  s.addText("PLAN AND PROGRESS", { placeholder: "kicker" });
  s.addText("Progress against the eight-week plan", { placeholder: "title" });
  const plan = [
    ["Weeks 1–2", "DONE", C.accent5, C.background1, [["check", "Checkpoint and replay on MetaAgent"], ["check", "Baselines"], ["check", "Pilot"], ["check", "Metric frozen (J, λ = 0.25)"]]],
    ["Weeks 3–4", "DONE", C.accent5, C.background1, [["check", "Replay bank"], ["check", "Passive, random and uncertainty selection"], ["check", "Baseline learners"]]],
    ["Weeks 5–6", "DONE", C.accent5, C.background1, [["check", "Our replay selector"], ["check", "Main held-out tests: two sealed passes"], ["equalT", "Result: matched random, beat passive"]]],
    ["Weeks 7–8 · now", "IN PROGRESS", C.accent3, C.text1, [["check", "New domains + schema agent"], ["half", "Ablations: first round done"], ["check", "Release: code, guide, tests"], ["empty", "Final report with passes 3–5"]]],
  ];
  cols(4, 0.3).forEach(({ x, w }, i) => {
    const [h1, st, pf, pc, items] = plan[i], y = 1.85;
    card(s, x, y, w, 4.0, i === 3 ? { line: HX.accent2, lw: 1.75, name: "plan " + h1 } : { name: "plan " + h1 });
    T(s, h1, { x: x + 0.25, y: y + 0.25, w: w - 0.5, h: 0.38, fontSize: 18, bold: true });
    pill(s, st, x + 0.25, y + 0.72, st.length > 6 ? 1.55 : 0.85, 0.32, pf, pc, { fontSize: 11 });
    let iy = y + 1.3;
    items.forEach(([ic, t], j) => {
      const lines = Math.ceil(t.length / 22);
      s.addImage({ data: I[ic], x: x + 0.25, y: iy + 0.04, w: 0.24, h: 0.24, altText: ic === "check" ? "done" : ic === "half" ? "partly done" : ic === "empty" ? "not started" : "result", objectName: "status " + h1 + " " + j });
      T(s, t, { x: x + 0.6, y: iy, w: w - 0.8, h: lines * 0.25, fontSize: 14 });
      iy += lines * 0.25 + 0.2;
    });
  });
  const kp = [["$66.56", "recorded LLM spend across all passes", 1.35], ["2,238", "held-out changes scored", 1.0], ["129", "offline tests, no API calls", 0.8]];
  cols(3, 0.3).forEach(({ x, w }, i) => {
    const [n, l, nw] = kp[i];
    T(s, n, { x, y: 6.1, w: nw, h: 0.72, fontSize: 28, bold: true, fontFace: NUM, color: C.accent1, valign: "middle" });
    T(s, l, { x: x + nw + 0.1, y: 6.1, w: w - nw - 0.1, h: 0.72, fontSize: 14, color: MUTED, valign: "middle" });
  });
  s.addNotes("Against the plan from the first review, weeks 1 to 6 are done, including both held-out experiments. We are in weeks 7-8: ablations ran once in pass 3 (exploratory), error analysis so far is failure counts (248 continues after a breaking change, 149 stalls, 3 horizon hits), the code and guide are released, and the report still needs pass 3. Passes 4-5 added two new domains and the schema agent in weeks 7-8. Spend: $21.62 recorded for passes 1-2 plus about $1 unlogged, $14.00 for pass 3, $20.97 for pass 4 and $9.97 for pass 5.");

  // ===== 15. What is left =====
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "What is left" });
  s.addText("WHAT IS LEFT", { placeholder: "kicker" });
  s.addText("What is left before the final report", { placeholder: "title" });
  const left = [
    ["fileW", "Write up all five passes", "Add passes 3–5 to the report; report_extended.pdf already covers 4–5.", "MUST DO", C.text2, C.background1],
    ["layersW", "Harder cases where learning can add value", "Hedged wording, overridden statements, group chains; independent human labels come first.", "MUST DO", C.text2, C.background1],
    ["msgW", "Free-form messages", "Test on messages others wrote (e.g. MemoryArena group travel), not our templates.", "SHOULD DO", C.accent1, C.background1],
    ["usersW", "Extend the live app", "Three or more travelers, cheapest-plan scoring, and tests for repeat failures.", "SHOULD DO", C.accent1, C.background1],
    ["flask", "Schema agent follow-ups", "Fix hotel-only recovery, then a frozen, pre-registered test.", "IF TIME", "D5D9DF", C.text1],
  ];
  left.forEach(([ic, h1, b, tag, tf, tc2], i) => {
    const y = 1.85 + i * 0.98;
    card(s, X0, y, CW, 0.86, { name: "left " + (i + 1) });
    iconCircle(s, I[ic], X0 + 0.22, y + 0.18, 0.5, i < 2 ? C.accent2 : C.text2, h1);
    T(s, h1, { x: X0 + 0.95, y: y + 0.1, w: 9.0, h: 0.32, fontSize: 16, bold: true });
    T(s, b, { x: X0 + 0.95, y: y + 0.43, w: 9.4, h: 0.34, fontSize: 14, color: MUTED });
    pill(s, tag, X0 + CW - 1.5, y + 0.26, 1.3, 0.34, tf, tc2, { fontSize: 11 });
  });
  s.addNotes("Next steps. Must: put the pass-3 and pass-4 results into the report as a measurement study.Must: harder cases where one stored fact cannot decide the action (hedged wording, superseded statements, group cascades, no alternative); this is where learning and smart replay selection can add value. Each of us first labels the hedged phrases independently; a simulated check still favoured the rule (0.160 vs 0.186 J), so we gather labels before a paid pilot. Should: free-form messages written by others; on our own 48 hand-written changes our system had higher success (93.8% vs 91.7%) at a third of the existing team's cost. Should: extend the live app to three or more travelers, cheapest-plan scoring and repeat-failure tests. If time: more ablation replicates and a second model family.");

  // ===== 16. Closing =====
  s = pres.addSlide({ masterName: "CLOSING_DARK", sectionTitle: "What is left" });
  s.addText("Questions?", { placeholder: "title" });
  T(s, "Structured memory made recovery about half as costly on unseen tasks in three TravelPlanner domains, and a schema agent lets one system handle any request mix. Next, we take on harder cases where one fact is not enough.",
    { x: 0.9, y: 3.25, w: 11.0, h: 1.4, fontSize: 20, color: ONDARK });
  T(s, "Ayush Verma  ·  Arya Shidore  ·  Sriya Rallabandi", { x: 0.9, y: 5.0, w: 11.0, h: 0.4, fontSize: 15, color: C.accent3 });
  s.addNotes("Close on the two answers: memory makes recovery about half as costly on unseen tasks, now in flights, restaurants and full trips (question B), and equal-cost testing gives a clear answer on replay selection (question A). Then take questions.");

  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})().catch((e) => { console.error(e); process.exit(1); });
