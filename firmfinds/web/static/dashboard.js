// The admin dashboard (redone for prep sheets, 2026-11-18): how sheets are doing, from
// /api/dashboard, which answers only the accounts in ADMIN_USER_IDS (research/run_stats.py).
// There is no address for it: accounts.js loads this module when an admin clicks Dashboard, and
// it shows as a view of the page, under the top bar and menu, like Settings.
//
// Laid out from research on dashboards: the most important numbers on one screen, read at
// a glance (Few, Information Dashboard Design); overview first, then a period to filter
// by, then details on demand (Shneiderman, 1996); the top row is Google's four "golden
// signals" for watching a service: traffic, errors, latency and saturation (Beyer et al.,
// Site Reliability Engineering); each section says the question it answers (Janes,
// Sillitti and Succi, 2013); figures beside the same figure for the period before, since
// dashboards serve monitoring and problem solving (Velcu-Laitinen and Yigitbasioglu,
// 2012); and a way to copy or download what's shown, since dashboard users mostly take
// numbers out to share them (Tory et al., 2021).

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
const percent = (share) =>
  share === null || share === undefined ? "–" : `${Math.round(share * 100)}%`;
const plural = (count, one, many = `${one}s`) => `${number(count)} ${count === 1 ? one : many}`;
const dayLabel = (day) =>
  new Date(`${day}T12:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
const timeLabel = (iso) =>
  new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });

// How the website was found, and where the company facts came from, in plain words.
const FOUND_BY = {
  posting: "Named in the posting",
  list: "On the list of known sites",
  lookup: "AI lookup",
  search: "AI lookup with a paid search",
  typed: "Typed in by the person",
};
// Where a posting was read, as the posting reader names it ("the page"), for a label.
const SOURCE = { "the page": "Company's own page", "the pasted text": "Pasted text" };
const sourceLabel = (source) => SOURCE[source] || source || "unknown";
const BRIEF_KIND = {
  new: "New research",
  update: "Update of the account's brief",
  reused: "Account's brief from the last day",
};

// "up 3 from 5": the change against the period before, in words and an arrow, never color
// alone. Whether up is good depends on the figure, so it isn't colored at all.
function change(now, before, unit = "", digits = 0) {
  if (now === null || now === undefined || before === null || before === undefined) {
    return "nothing to compare with yet";
  }
  const difference = Math.round((now - before) * 10 ** digits) / 10 ** digits;
  if (difference === 0) return `same as before (${number(before, digits)}${unit})`;
  const arrow = difference > 0 ? "▲ up" : "▼ down";
  return `${arrow} ${number(Math.abs(difference), digits)}${unit} from ${number(before, digits)}${unit}`;
}

// ----- Pieces -----

// A section: its title, the question it answers, and what answers it (Janes et al.).
function section(title, why, ...content) {
  const box = element("section", "dashboard-section");
  box.append(element("h2", "", title), element("p", "dashboard-why", why), ...content);
  return box;
}

// A tiny trend line under a tile: no axes, its values in the tile's own words.
function sparkline(values) {
  const width = 120;
  const height = 28;
  const most = Math.max(1, ...values);
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const points = values.map(
    (value, n) =>
      `${(n * step).toFixed(1)},${(height - 2 - (value / most) * (height - 4)).toFixed(1)}`,
  );
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("class", "sparkline");
  svg.setAttribute("aria-hidden", "true");
  const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  line.setAttribute("points", points.join(" "));
  svg.append(line);
  return svg;
}

// One of the four numbers at the top.
function signal(label, value, notes, trend) {
  const box = element("div", "signal");
  box.append(element("p", "signal-label", label), element("p", "signal-value", value));
  for (const note of notes) box.append(element("p", "signal-note", note));
  if (trend) box.append(trend);
  return box;
}

function signals(data) {
  const { now, before, days } = data;
  const perDay = data.per_day;
  const period = `the ${days} days before`;
  const box = element("div", "signals");
  const meter = element("div", "credit-meter");
  meter.setAttribute("aria-hidden", "true");
  if (data.credits_left !== null) {
    const full = Math.max(1000, data.credits_left);
    const fill = element("span", "credit-fill");
    fill.style.width = `${(data.credits_left / full) * 100}%`;
    const reserve = element("span", "credit-reserve");
    reserve.style.left = `${(data.credit_reserve / full) * 100}%`;
    meter.append(fill, reserve);
  }
  box.append(
    signal(
      "Prep sheets built",
      number(now.sheets),
      [change(now.sheets, before.sheets), period],
      sparkline(perDay.map((day) => day.sheets)),
    ),
    signal("Failures", number(now.failures), [
      `${plural(now.sheets_with_errors, "sheet")} with a failed step, ${plural(now.refused, "link")} that couldn't be read`,
      change(now.failures, before.failures),
    ]),
    signal(
      "Time to a sheet",
      now.median_seconds === null ? "–" : `${number(now.median_seconds)} s`,
      [
        now.slowest_seconds === null
          ? "typical time"
          : `typical; 9 in 10 under ${number(now.slowest_seconds)} s`,
        change(now.median_seconds, before.median_seconds, " s"),
      ],
    ),
    signal(
      "Tavily credits left",
      data.credits_left === null ? "–" : number(data.credits_left),
      data.credits_left === null
        ? ["Tavily's counter couldn't be read"]
        : [
            `about ${plural(data.sheets_left, "new sheet")} at ${number(data.credits_per_sheet, 1)} credits each`,
            `${number(data.credit_reserve)} held back; ${number(now.credits, 1)} used in ${days} days`,
          ],
      meter,
    ),
  );
  return box;
}

// Horizontal bars with their values written beside them: position and length, the easiest
// encodings to read (Few). The bars only repeat the numbers, so screen readers skip them.
function bars(rows, { empty, format = number, max } = {}) {
  if (!rows.length) return element("p", "muted", empty);
  const most = max ?? Math.max(1, ...rows.map((row) => row.value ?? 0));
  const list = element("ul", "bar-list");
  for (const row of rows) {
    const item = element("li");
    const track = element("span", "bar-track");
    track.setAttribute("aria-hidden", "true");
    const fill = element("span", "bar-fill");
    fill.style.width = `${((row.value ?? 0) / most) * 100}%`;
    track.append(fill);
    item.append(
      element("span", "bar-label", row.label),
      track,
      element("span", "bar-value", format(row.value)),
    );
    list.append(item);
  }
  return list;
}

// One bar per day, one series, so no legend: the section names it. Hovering or focusing a
// bar shows its day and value; the latest sheets table below has the rows themselves.
function dayChart(days, key, unit, unitWords = unit.toLowerCase()) {
  const width = 640;
  const height = 200;
  const left = 36;
  const bottom = 28;
  const top = 12;
  const most = Math.max(1, ...days.map((day) => day[key]));
  const slot = (width - left) / days.length;
  const barWidth = Math.max(3, slot - 2); // a 2px gap between bars
  const y = (value) => top + (height - top - bottom) * (1 - value / most);
  const box = element("div", "chart");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("role", "group"); // its bars can each be focused and read out
  const total = days.reduce((sum, day) => sum + day[key], 0);
  svg.setAttribute(
    "aria-label",
    `${unit} per day for the last ${days.length} days, ${number(total, 1)} in all.`,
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
      number(value, 1),
    );
  }
  const tip = element("div", "chart-tip");
  tip.hidden = true;
  const every = Math.ceil(days.length / 8); // at most about 8 dates along the bottom
  days.forEach((day, n) => {
    const x = left + n * slot + (slot - barWidth) / 2;
    const words = `${dayLabel(day.day)}: ${number(day[key], 1)} ${unitWords}`;
    if (day[key] > 0) {
      const barHeight = Math.max(2, y(0) - y(day[key]));
      const r = Math.min(4, barWidth / 2, barHeight); // rounded at the top, on the baseline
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
    if ((days.length - 1 - n) % every === 0) {
      const last = n === days.length - 1; // ends at the edge, so it isn't cut off
      add(
        "text",
        {
          x: last ? width : left + n * slot + slot / 2,
          y: height - 8,
          class: "chart-axis",
          "text-anchor": last ? "end" : "middle",
        },
        dayLabel(day.day),
      );
    }
  });
  box.append(svg, tip);
  return box;
}

function figures(rows) {
  const list = element("dl", "figures");
  for (const [label, value] of rows) {
    const item = element("div");
    item.append(element("dt", "", label), element("dd", "", value));
    list.append(item);
  }
  return list;
}

function scrolling(table, name) {
  const scroll = element("div", "table-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", `${name} (scrolls sideways)`);
  scroll.append(table);
  return scroll;
}

function table(headings, rows, numbers = []) {
  const box = element("table", "runs-table");
  const head = element("tr");
  headings.forEach((name, n) => {
    const cell = element("th", numbers.includes(n) ? "number" : "", name);
    cell.scope = "col";
    head.append(cell);
  });
  box.createTHead().append(head);
  const body = box.createTBody();
  for (const cells of rows) {
    const row = body.insertRow();
    cells.forEach((text, n) =>
      row.append(element("td", numbers.includes(n) ? "number" : "", text)),
    );
  }
  return box;
}

// Which model does which job on this server, so a model change can be confirmed live.
function modelsTable(models) {
  return scrolling(
    table(
      ["Job", "Main model", "Backups, in order"],
      models.map(({ job, main, backups }) => [job, main, backups.join(", ") || "–"]),
    ),
    "AI models table",
  );
}

// Each sheet's details, shown under its row on demand (Shneiderman's details on demand).
// Tokens are only in the CSV: Lumen is free, so they rarely matter here (2026-11-19).
function sheetDetails(sheet) {
  return figures([
    ["Posting read from", `${sourceLabel(sheet.source)}${sheet.site ? ` (${sheet.site})` : ""}`],
    ["Website", FOUND_BY[sheet.found_by] || sheet.found_by],
    ["Company facts", BRIEF_KIND[sheet.brief] || sheet.brief],
    ["Fields the posting stated", sheet.fields.join(", ") || "none beyond company and role"],
    ["Talking points, questions", `${sheet.points}, ${sheet.questions}`],
    ["Left out (no cited fact)", number(sheet.dropped)],
    ["Empty sections", number(sheet.empty_sections)],
    // Sheets from before 2026-11-19 didn't look for values or interview steps.
    [
      "Values, interview steps found",
      sheet.values === undefined
        ? "not looked for"
        : `${number(sheet.values)}, ${number(sheet.interview_steps)}`,
    ],
    ["Backup models", sheet.backup_models.join(", ") || "none"],
    ["Steps that failed", number(sheet.errors)],
  ]);
}

function latestSheets(sheets, days) {
  const headings = [
    "When",
    "Company",
    "Role",
    "Posting from",
    "Seconds",
    "Credits",
    "Problems",
    "",
  ];
  const box = element("table", "runs-table latest-sheets");
  const head = element("tr");
  headings.forEach((name, n) => {
    const cell = element("th", [4, 5, 6].includes(n) ? "number" : "", name);
    cell.scope = "col";
    if (n === 7) cell.append(element("span", "visually-hidden", "Details"));
    head.append(cell);
  });
  box.createTHead().append(head);
  const body = box.createTBody();
  if (!sheets.length) {
    const cell = element("td", "muted", `No prep sheets in the last ${days} days.`);
    cell.colSpan = headings.length;
    body.insertRow().append(cell);
  }
  sheets.forEach((sheet, n) => {
    const row = body.insertRow();
    const problems = sheet.errors + (sheet.backup_models.length ? 1 : 0);
    const cells = [
      timeLabel(sheet.started_at),
      sheet.company,
      sheet.role || "–",
      sourceLabel(sheet.source),
      number(sheet.seconds),
      number(sheet.tavily_credits, 1),
      problems ? number(problems) : "none",
    ];
    cells.forEach((text, i) =>
      row.append(element("td", [4, 5, 6].includes(i) ? "number" : "", text)),
    );
    const details = body.insertRow();
    details.className = "sheet-details";
    details.hidden = true;
    const detailsCell = element("td");
    detailsCell.colSpan = headings.length;
    detailsCell.id = `sheet-details-${n}`;
    detailsCell.append(sheetDetails(sheet));
    details.append(detailsCell);
    const toggle = element("button", "link-button", "Details");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-controls", detailsCell.id);
    toggle.addEventListener("click", () => {
      details.hidden = !details.hidden;
      toggle.setAttribute("aria-expanded", String(!details.hidden));
      toggle.textContent = details.hidden ? "Details" : "Hide";
    });
    const toggleCell = element("td");
    toggleCell.append(toggle);
    row.append(toggleCell);
  });
  return scrolling(box, "Latest prep sheets table");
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

// ----- Taking the numbers out (Tory et al.: shared as copies and files) -----

const CSV_COLUMNS = [
  ["started_at", "When"],
  ["company", "Company"],
  ["role", "Role"],
  ["source", "Posting read from"],
  ["site", "Posting site"],
  ["found_by", "Website found by"],
  ["brief", "Company facts"],
  ["fields", "Fields stated"],
  ["points", "Talking points"],
  ["questions", "Questions"],
  ["dropped", "Left out"],
  ["empty_sections", "Empty sections"],
  ["likely_questions", "Questions they may ask"],
  ["values", "Values found"],
  ["interview_steps", "Interview steps found"],
  ["seconds", "Seconds"],
  ["tavily_credits", "Tavily credits"],
  ["tokens", "Tokens"],
  ["errors", "Failed steps"],
  ["backup_models", "Backup models"],
];

// A cell as a spreadsheet reads it safely: quoted, and never starting a formula.
function csvCell(value) {
  let text = Array.isArray(value) ? value.join("; ") : String(value ?? "");
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return `"${text.replaceAll('"', '""')}"`;
}

function sheetsCsv(sheets) {
  const lines = [CSV_COLUMNS.map(([, title]) => csvCell(title)).join(",")];
  for (const sheet of sheets) lines.push(CSV_COLUMNS.map(([key]) => csvCell(sheet[key])).join(","));
  return `${lines.join("\r\n")}\r\n`;
}

function summaryText(data) {
  const { now, before, days } = data;
  return [
    `FirmFinds, the ${days} days to ${dayLabel(data.today)}:`,
    `• ${plural(now.sheets, "prep sheet")} (${number(before.sheets)} the ${days} days before)`,
    `• ${plural(now.failures, "failure")}: ${plural(now.sheets_with_errors, "sheet")} with a failed step, ${plural(now.refused, "link")} that couldn't be read`,
    `• Typical time to a sheet: ${now.median_seconds === null ? "–" : `${number(now.median_seconds)} s`}`,
    `• Tavily credits: ${number(now.credits, 1)} used, ${number(data.credits_left)} left (about ${plural(data.sheets_left, "new sheet")})`,
  ].join("\n");
}

// ----- The dashboard -----

// Sheets have been counted only since the dashboard began recording them (2026-11-18), so
// an empty dashboard says why instead of looking broken.
const COUNTED_SINCE = "November 18, 2026";

function render(data) {
  const quality = data.quality;
  const nothingYet = data.now.sheets === 0 && data.before.sheets === 0 && !data.now.refused;
  const fields = quality.fields.map(({ field, share }) => ({ label: field, value: share }));
  return [
    section(
      "At a glance",
      "Is FirmFinds working, fast, and not running out? The four numbers that answer it, against the period before.",
      ...(nothingYet
        ? [
            element(
              "p",
              "notice dashboard-empty",
              `No prep sheets counted yet. Sheets are counted from ${COUNTED_SINCE}, when the dashboard began recording them; build one and it shows here.`,
            ),
          ]
        : []),
      signals(data),
    ),
    section(
      "Limits right now",
      "Is a limit stopping people at this moment? A red cross means it is.",
      limitsList(data.limits || []),
    ),
    section(
      "Prep sheets per day",
      "When do people build sheets? Hover or focus a bar for its day.",
      dayChart(data.per_day, "sheets", "Prep sheets"),
    ),
    section(
      "Tavily credits per day",
      "Where did the month's search credits go?",
      dayChart(data.per_day, "credits", "Tavily credits", "Tavily credits"),
    ),
    section(
      "Where postings come from",
      "Which job sites do people paste, and which can't be read? A site that keeps refusing is the next reader to build.",
      bars(
        data.sources.map(({ name, sheets }) => ({ label: sourceLabel(name), value: sheets })),
        { empty: "No prep sheets in this period." },
      ),
      element("h3", "", "Links that couldn't be read"),
      bars(
        data.refused_sites.map(({ site, count }) => ({ label: site, value: count })),
        { empty: "None: every link was read." },
      ),
    ),
    section(
      "How the company's website was found",
      "Is the list of 535 known sites earning its keep? An AI lookup is one AI call; a paid search is one Tavily credit.",
      bars(
        data.found_by.map(({ how, sheets }) => ({ label: FOUND_BY[how] || how, value: sheets })),
        { empty: "No prep sheets in this period." },
      ),
    ),
    section(
      "Sheet quality",
      "Are sheets full and grounded? How often postings state each field, and what the sheets kept and left out.",
      element("h3", "", "Postings that state each field"),
      bars(fields, { format: percent, max: 1, empty: "No prep sheets in this period." }),
      figures([
        ["Talking points per sheet", number(quality.points, 1)],
        ["Questions per sheet", number(quality.questions, 1)],
        ["Left out per sheet (no cited fact)", number(quality.dropped, 1)],
        ["Sheets with an empty section", percent(quality.empty_share)],
        ["Sheets with the company's values", percent(quality.values_share)],
        ["Sheets with interview steps", percent(quality.interview_share)],
        ["Sheets using a backup AI model", percent(quality.backup_share)],
      ]),
    ),
    section(
      "Cost by where the company facts came from",
      "How much does reusing research save? A sheet on a company researched in the last day costs no credits.",
      data.cost.length
        ? scrolling(
            table(
              ["Company facts", "Sheets", "Credits each", "Seconds each"],
              data.cost.map((row) => [
                BRIEF_KIND[row.brief] || row.brief,
                number(row.sheets),
                number(row.credits, 1),
                number(row.seconds),
              ]),
              [1, 2, 3],
            ),
            "Cost table",
          )
        : element("p", "muted", "No prep sheets in this period."),
    ),
    section(
      "AI models in use",
      "Which model does each job on the live server?",
      modelsTable(data.models),
    ),
    section(
      "Latest prep sheets",
      "What happened in a particular sheet? Open its details.",
      latestSheets(data.recent, data.days),
    ),
  ];
}

// Opens the dashboard as a view of the page, under the top bar and menu (accounts.js,
// showDashboardView): the site's dotted band with its title and controls, then the
// sections. Close, Back, the logo, Home or another page leave it.
export async function openDashboard(headers) {
  const view = element("section", "plain-page dashboard-page");
  view.id = "dashboard-page";
  view.setAttribute("aria-labelledby", "dashboard-title");
  const band = element("header", "page-band");
  const inner = element("div", "page-band-inner");
  const top = element("div", "dashboard-top");
  const title = element("h1", "", "Dashboard");
  title.id = "dashboard-title";
  title.tabIndex = -1; // focus moves here when it opens
  const close = element("button", "small", "Close");
  close.type = "button";
  close.addEventListener("click", () => closeDashboardView()); // accounts.js
  top.append(title, close);
  const lead = element("p", "page-lead", "How prep sheets are doing. Only admins can see this.");
  // The period: a segmented control like Settings' choices (Shneiderman: filter).
  const periods = element("fieldset", "segmented");
  periods.append(element("legend", "visually-hidden", "Period"));
  const controls = element("div", "dashboard-controls");
  const copy = element("button", "small", "Copy summary");
  copy.type = "button";
  const download = element("button", "small", "Download CSV");
  download.type = "button";
  controls.append(periods, copy, download);
  inner.append(top, lead, controls);
  band.append(inner);
  const status = element("p", "dashboard-status", "Loading…");
  status.setAttribute("role", "status");
  const content = element("div", "dashboard-content");
  content.append(status);
  view.append(band, content);
  showDashboardView(view); // accounts.js
  window.dotBand?.(band); // band.js: the dots and their lens, as on every page
  title.focus();

  let shown = null;
  async function load(days) {
    status.textContent = "Loading…";
    content.replaceChildren(status);
    let response;
    try {
      response = await fetch(`/api/dashboard?days=${days}`, { headers });
    } catch {
      status.textContent = "Couldn't reach FirmFinds. Check your connection, then try again.";
      return;
    }
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      status.textContent = body.error || "Couldn't load the dashboard.";
      return;
    }
    shown = body;
    content.replaceChildren(...render(body));
  }

  for (const days of [7, 14, 30]) {
    const option = element("label", "segment");
    const input = element("input");
    input.type = "radio";
    input.name = "dashboard-period";
    input.value = String(days);
    input.checked = days === 7;
    input.addEventListener("change", () => load(days));
    option.append(input, element("span", "", `${days} days`));
    periods.append(option);
  }
  copy.addEventListener("click", async () => {
    if (!shown) return;
    try {
      await navigator.clipboard.writeText(summaryText(shown));
      copy.textContent = "Copied ✓";
    } catch {
      copy.textContent = "Couldn't copy";
    }
    setTimeout(() => (copy.textContent = "Copy summary"), 2000);
  });
  download.addEventListener("click", () => {
    if (!shown) return;
    const file = new Blob([sheetsCsv(shown.sheets || [])], { type: "text/csv" });
    const link = element("a");
    link.href = URL.createObjectURL(file);
    link.download = `FirmFinds_sheets_${shown.today}_${shown.days}_days.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });
  await load(7);
}
