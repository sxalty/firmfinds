// The quality dashboard: cost and quality of recent research runs, from /api/dashboard,
// which answers only the accounts in ADMIN_USER_IDS (research/run_stats.py). There is no
// page for it: app.js loads this module when an admin clicks the Dashboard button, and it
// opens over the app in a full-screen dialog.

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const number = (value, digits = 0) =>
  value === null || value === undefined
    ? "–"
    : Number(value).toLocaleString(undefined, { maximumFractionDigits: digits });

const COLUMNS = [
  ["When", ""],
  ["Company", ""],
  ["Mode", ""],
  ["Credits", "number"],
  ["Pages read free", "number"],
  ["Tokens", "number"],
  ["Seconds", "number"],
  ["Claims removed", "number"],
  ["Bullets", "number"],
  ["Backup model", ""],
  ["Errors", "number"],
  ["Reviewer accuracy", "number"],
];

// "Credits per brief 10.6, last week 13.3": this week's figure, and last week's to compare.
function tile(label, value, last, digits = 1, note = "") {
  const box = element("div", "stat-tile");
  box.append(element("p", "stat-label", label), element("p", "stat-value", number(value, digits)));
  const compare = last === undefined ? note : `last week ${number(last, digits)}`;
  if (compare) box.append(element("p", "stat-note", compare));
  return box;
}

function tiles({
  credits_left: creditsLeft,
  new_briefs_left: briefsLeft,
  credits_per_new_brief: creditsEach,
  credit_reserve: reserve,
  this_week: now,
  last_week: before,
  questions_week: questions,
  reports_week: reports,
}) {
  const share = (value) => (value === null ? null : value * 100);
  const box = element("div", "stat-tiles");
  box.append(
    tile(
      "Tavily credits left this month",
      creditsLeft,
      undefined,
      0,
      creditsLeft === null ? "couldn't be read" : "from Tavily",
    ),
    tile(
      "New-company briefs left this month",
      briefsLeft,
      undefined,
      0,
      `about ${creditsEach} credits each, ${reserve} held back`,
    ),
    tile("Briefs", now.briefs, before.briefs, 0),
    tile("Credits per brief", now.credits, before.credits),
    tile("Tokens per brief", now.tokens, before.tokens, 0),
    tile("Seconds per brief", now.seconds, before.seconds),
    tile("Claims removed by the fact check, per brief", now.removed_claims, before.removed_claims),
    tile("Bullets per brief", now.bullets, before.bullets),
    tile("Reviewer accuracy (of 5, an AI's opinion)", now.accuracy, before.accuracy),
    tile("Briefs using a backup model (%)", share(now.backup_share), share(before.backup_share), 0),
    tile("Briefs with a step error (%)", share(now.error_share), share(before.error_share), 0),
    tile("Questions asked (Ask your briefs)", questions, undefined, 0, "this week"),
    tile("Problem reports from readers", reports, undefined, 0, "this week"),
  );
  return box;
}

// One bar per day, one series: no legend, the section title names it. Hovering or
// focusing a bar shows its day, credits, and briefs; the runs table below has the rows.
function chart(days) {
  const width = 640;
  const height = 220;
  const left = 36;
  const bottom = 28;
  const top = 12;
  const most = Math.max(1, ...days.map((day) => day.credits));
  const slot = (width - left) / days.length;
  const barWidth = Math.max(6, slot - 6);
  const y = (value) => top + (height - top - bottom) * (1 - value / most);
  const box = element("div", "chart");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  // A group, not an image: its bars can each be focused and read out.
  svg.setAttribute("role", "group");
  const total = days.reduce((sum, day) => sum + day.credits, 0);
  svg.setAttribute(
    "aria-label",
    `Tavily credits per day for the last ${days.length} days, ${total} in all.`,
  );
  const add = (tag, attributes, text) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    if (text !== undefined) node.textContent = text;
    svg.append(node);
    return node;
  };
  for (const value of [0, most]) {
    add("line", { x1: left, x2: width, y1: y(value), y2: y(value), class: "chart-grid" });
    add(
      "text",
      { x: left - 6, y: y(value) + 4, class: "chart-axis", "text-anchor": "end" },
      number(value),
    );
  }
  const tip = element("div", "chart-tip");
  tip.hidden = true;
  days.forEach((day, n) => {
    const x = left + n * slot + (slot - barWidth) / 2;
    const label = new Date(`${day.day}T12:00:00`).toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
    });
    const words = `${label}: ${day.credits} credits, ${day.briefs} ${day.briefs === 1 ? "brief" : "briefs"}`;
    if (day.credits > 0) {
      const barHeight = Math.max(2, y(0) - y(day.credits));
      // Rounded at the top only: a 4px radius drawn as a path anchored to the baseline.
      const r = Math.min(4, barWidth / 2, barHeight);
      const barTop = y(0) - barHeight;
      add("path", {
        d: `M${x},${y(0)} V${barTop + r} Q${x},${barTop} ${x + r},${barTop} H${x + barWidth - r} Q${x + barWidth},${barTop} ${x + barWidth},${barTop + r} V${y(0)} Z`,
        class: "chart-bar",
      });
    }
    // A hit area the full height of the slot, bigger than the bar, for hover and focus.
    const hit = add("rect", {
      x: left + n * slot,
      y: top,
      width: slot,
      height: height - top - bottom,
      class: "chart-hit",
      tabindex: 0,
    });
    hit.setAttribute("role", "img");
    hit.setAttribute("aria-label", words);
    const show = () => {
      tip.textContent = words;
      tip.hidden = false;
      tip.style.left = `${((left + n * slot + slot / 2) / width) * 100}%`;
    };
    hit.addEventListener("mouseenter", show);
    hit.addEventListener("focus", show);
    hit.addEventListener("mouseleave", () => (tip.hidden = true));
    hit.addEventListener("blur", () => (tip.hidden = true));
    if (n % 2 === days.length % 2 || days.length <= 7) {
      add(
        "text",
        {
          x: left + n * slot + slot / 2,
          y: height - 8,
          class: "chart-axis",
          "text-anchor": "middle",
        },
        label,
      );
    }
  });
  box.append(svg, tip);
  return box;
}

// Which model does which job on this server, so a model change can be confirmed live.
function modelsTable(models) {
  const table = element("table", "runs-table");
  const head = element("tr");
  for (const name of ["Job", "Main model", "Backups, in order"]) {
    const cell = element("th", "", name);
    cell.scope = "col";
    head.append(cell);
  }
  table.createTHead().append(head);
  const body = table.createTBody();
  for (const { job, main, backups } of models) {
    const row = body.insertRow();
    for (const text of [job, main, backups.join(", ") || "–"]) row.append(element("td", "", text));
  }
  const scroll = element("div", "table-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", "AI models table (scrolls sideways)");
  scroll.append(table);
  return scroll;
}

function runsTable(runs) {
  const table = element("table", "runs-table");
  const head = element("tr");
  for (const [name, className] of COLUMNS) {
    const cell = element("th", className, name);
    cell.scope = "col";
    head.append(cell);
  }
  table.createTHead().append(head);
  const body = table.createTBody();
  if (!runs.length) {
    const cell = element("td", "muted", "No research runs in the last 14 days.");
    cell.colSpan = COLUMNS.length;
    body.insertRow().append(cell);
  }
  for (const run of runs) {
    const row = body.insertRow();
    const when = new Date(run.started_at); // with its time zone (run_stats.py)
    const cells = [
      when.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      }),
      run.company,
      run.mode,
      number(run.tavily_credits),
      number(run.free_reads),
      number(run.tokens),
      number(run.seconds),
      number(run.removed_claims),
      number(run.bullets),
      run.backup_models.join(", ") || "–",
      number(run.errors),
      number(run.accuracy),
    ];
    cells.forEach((text, n) => row.append(element("td", COLUMNS[n][1], text)));
  }
  const scroll = element("div", "table-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", "Latest runs table (scrolls sideways)");
  scroll.append(table);
  return scroll;
}

const REASONS = {
  wrong: "The fact is wrong",
  outdated: "It's outdated",
  other_company: "It's about another company",
  source: "The source doesn't say this",
  other: "Something else",
};

// Readers' problem reports (research/reports.py): what they flagged, newest first.
function reportsTable(reports) {
  if (!reports.length) return element("p", "muted", "No problem reports in the last 14 days.");
  const table = element("table", "runs-table reports-table");
  const head = element("tr");
  for (const name of ["When", "Company", "What's wrong", "Line", "Note"]) {
    const cell = element("th", "", name);
    cell.scope = "col";
    head.append(cell);
  }
  table.createTHead().append(head);
  const body = table.createTBody();
  for (const report of reports) {
    const row = body.insertRow();
    const when = new Date(report.created_at).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
    for (const text of [
      when,
      report.company,
      REASONS[report.reason] || report.reason,
      report.line,
      report.note || "–",
    ]) {
      row.append(element("td", "", text));
    }
  }
  const scroll = element("div", "table-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", "Problem reports table (scrolls sideways)");
  scroll.append(table);
  return scroll;
}

// Each limit with a green tick when it's fine or a red cross when it's stopping people now
// (accounts/usage.py). The owner chose this over an outside alert service (2026-11-11), as ticks
// and crosses (2026-11-14). The hidden word says the same for screen readers.
function limitsList(limits) {
  const list = element("ul", "limit-checks");
  for (const { name, ok, detail } of limits) {
    const row = element("li", ok ? "ok" : "stopped");
    const icon = element("span", "limit-icon", ok ? "✓" : "✕");
    icon.setAttribute("aria-hidden", "true");
    const text = element("span");
    text.append(
      element("span", "visually-hidden", ok ? "Fine: " : "Stopping people: "),
      element("strong", "", name),
      ` ${detail}`,
    );
    row.append(icon, text);
    list.append(row);
  }
  return list;
}

function section(title, content) {
  const box = element("section");
  box.append(element("h2", "", title), content);
  return box;
}

// Opens the dashboard over the app; Close or Escape returns to it.
export async function openDashboard(headers) {
  const dialog = element("dialog", "dashboard-dialog");
  dialog.setAttribute("aria-labelledby", "dashboard-title");
  const top = element("div", "dashboard-top");
  const title = element("h1", "", "Quality dashboard");
  title.id = "dashboard-title";
  const close = element("button", "small", "Close");
  close.type = "button";
  close.addEventListener("click", () => dialog.close());
  top.append(title, close);
  const status = element("p", "dashboard-status", "Loading…");
  status.setAttribute("role", "status");
  dialog.append(
    top,
    element(
      "p",
      "muted",
      "What research runs cost and how good they were, for the last 14 days. Only admins can see this.",
    ),
    status,
  );
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  let response;
  try {
    response = await fetch("/api/dashboard", { headers });
  } catch {
    status.textContent = "Couldn't reach FirmFinds. Check your connection, then try again.";
    return;
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    status.textContent = body.error || "Couldn't load the dashboard.";
    return;
  }
  status.remove();
  dialog.append(
    section("Limits right now", limitsList(body.limits || [])),
    section("This week", tiles(body)),
    section("Tavily credits per day", chart(body.per_day)),
    section("AI models in use", modelsTable(body.models)),
    section("Latest runs", runsTable(body.recent)),
    section("Problem reports", reportsTable(body.reports || [])),
  );
}
