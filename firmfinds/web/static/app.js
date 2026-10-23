// FirmFinds: tabs, forms, live progress, and results.
// The server streams events (step, brief, companies, error, done); see web.py.

const $ = (selector) => document.querySelector(selector);

// ----- Tabs -----

const tabs = { research: $("#tab-research"), discover: $("#tab-discover") };
const panels = { research: $("#panel-research"), discover: $("#panel-discover") };

function showTab(name) {
  for (const [key, tab] of Object.entries(tabs)) {
    const selected = key === name;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    panels[key].hidden = !selected;
  }
}

for (const [name, tab] of Object.entries(tabs)) {
  tab.addEventListener("click", () => showTab(name));
  tab.addEventListener("keydown", (event) => {
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      const other = name === "research" ? "discover" : "research";
      showTab(other);
      tabs[other].focus();
    }
  });
}

// ----- Streaming a run -----

async function streamRun(url, handlers) {
  const response = await fetch(url, { headers: signedInHeaders() });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || "Couldn't reach FirmFinds. If nobody has used it for a while, it takes about a minute to wake up: wait a moment, then try again.");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    let end;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const kind = /^event: (.*)$/m.exec(chunk)?.[1];
      const data = JSON.parse(/^data: (.*)$/m.exec(chunk)?.[1] || "{}");
      handlers[kind]?.(data);
    }
  }
}

// ----- Progress -----

const stages = new Map(); // stage label -> { started, finished, failed, element }
let timer = null;

let runStarted = 0;

function secondsSinceStart() {
  return Math.round((Date.now() - runStarted) / 1000);
}

function showSteps(open) {
  $("#progress").hidden = !open;
  $("#progress-toggle").setAttribute("aria-expanded", String(open));
  $("#progress-toggle").textContent = open ? "Hide the steps" : "Show the steps";
}

function startProgress(title) {
  stages.clear();
  $("#progress").replaceChildren();
  showSteps(true);
  $("#progress-toggle").hidden = true;
  $("#status").hidden = false;
  $("#error").hidden = true;
  $("#result").hidden = true;
  runStarted = Date.now();
  const tick = () => {
    $("#status-title").textContent = `${title} (${secondsSinceStart()}s)`;
  };
  tick();
  timer = setInterval(tick, 1000);
}

// A finished run folds its checklist into one line, so on a phone the result is right
// below; a failed run keeps it open to show which step went wrong.
function stopProgress(title, fold = false) {
  clearInterval(timer);
  for (const stage of stages.values()) stage.finished = stage.started;
  renderStages();
  if (fold) {
    $("#status-title").textContent = `${title} · ${stages.size} steps in ${secondsSinceStart()}s`;
    $("#progress-toggle").hidden = false;
    showSteps(false);
  } else {
    $("#status-title").textContent = title;
  }
}

$("#progress-toggle").addEventListener("click", () => showSteps($("#progress").hidden));

function onStep({ phase, stage, failed }) {
  if (!stages.has(stage)) {
    const item = document.createElement("li");
    if (STAGE_TIPS[stage]) withTip(item, STAGE_TIPS[stage]);
    $("#progress").append(item);
    stages.set(stage, { started: 0, finished: 0, failed: false, element: item });
  }
  const entry = stages.get(stage);
  if (phase === "start") entry.started += 1;
  else entry.finished += 1;
  entry.failed ||= failed;
  renderStages();
}

function renderStages() {
  for (const [label, entry] of stages) {
    const done = entry.finished >= entry.started;
    const count = entry.started > 1 ? ` (${entry.finished} of ${entry.started})` : "";
    entry.element.className = done ? (entry.failed ? "warn" : "done") : "active";
    const icon = done ? (entry.failed ? "⚠" : "✓") : "";
    const note = entry.failed && done ? " — some results unavailable" : "";
    entry.element.innerHTML = "";
    const iconSpan = document.createElement("span");
    iconSpan.className = "icon";
    iconSpan.setAttribute("aria-hidden", "true");
    iconSpan.textContent = icon;
    entry.element.append(iconSpan, `${label}${count}${note}`);
  }
}

function showError(message) {
  const box = $("#error");
  box.textContent = message;
  box.hidden = false;
}

// ----- Forms -----

// Shows a form's error next to it; `field` is marked invalid and points to the message,
// so screen readers read the error when the field is focused.
function formError(form, message, field = null) {
  const box = form.querySelector(".form-error");
  box.textContent = message;
  box.hidden = !message;
  for (const input of form.querySelectorAll("[aria-invalid]")) {
    input.removeAttribute("aria-invalid");
    input.removeAttribute("aria-describedby");
  }
  if (field && message) {
    field.setAttribute("aria-invalid", "true");
    field.setAttribute("aria-describedby", box.id);
  }
}

function setBusy(busy) {
  for (const button of document.querySelectorAll("form button[type=submit]")) {
    button.disabled = busy;
  }
  $("#research-button").textContent = busy ? "Working…" : "Research";
  $("#discover-button").textContent = busy ? "Working…" : "Find companies";
}

async function run(form, url, title, doneTitle, handlers) {
  const missing = [...form.querySelectorAll("[required]")].find((input) => !input.value.trim());
  if (missing) {
    const label = form.querySelector(`label[for=${missing.id}]`).textContent;
    formError(form, `Please fill in “${label}”.`, missing);
    missing.focus();
    return;
  }
  formError(form, "");
  setBusy(true);
  startProgress(title);
  let finished = false;
  let failed = false;
  try {
    await streamRun(url, {
      step: onStep,
      error: ({ message }) => {
        failed = true;
        showError(message);
      },
      ...handlers,
      done: () => (finished = true),
    });
    stopProgress(failed ? "Couldn't finish" : finished ? doneTitle : "Stopped", finished && !failed);
  } catch (error) {
    stopProgress("Stopped");
    $("#status").hidden = stages.size === 0;
    // Bad input comes back before the run starts, so show it next to the form.
    if (stages.size === 0) formError(form, error.message);
    else showError(error.message);
  } finally {
    setBusy(false);
    refreshUses();
  }
}

$("#research-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  forgetStaleWebsite(); // pressing Enter right after typing a new name skips "change"
  if (form.company.value.trim() && !form.website.value.trim()) {
    if (keptName === form.company.value.trim()) {
      formError(form, `Enter the website of “${keptName}” to research it.`);
      $("#website").focus();
      return;
    }
    // Find the website first and let the user confirm it before credits are spent.
    formError(form, "");
    await lookUpWebsite(" Then press Research again.");
    return;
  }
  const params = new URLSearchParams({ company: form.company.value, website: form.website.value });
  const company = form.company.value.trim();
  run(form, `/api/research?${params}`, `Researching ${company}`, `Brief for ${company} is ready`, {
    brief: showBrief,
  });
});

$("#discover-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  const params = new URLSearchParams({
    industry: form.industry.value,
    location: form.location.value,
    size: form.size.value,
  });
  run(form, `/api/discover?${params}`, "Finding companies", "Companies found", {
    companies: showCompanies,
  });
});

// ----- Finding the website from the name -----

let lookupRequest = 0;
// The company name the website box belongs to, whether we filled it in or the user typed
// it. After one brief, a new name was researched with the old company's website.
let websiteFor = null;

// A website already in the box when the page appears or the name box is clicked belongs
// to the name already there. Browsers put both back after a reload, and without this the
// next name "adopted" the old website (the owner typed SmartWater and kept datadoghq.com).
function rememberWebsiteOwner() {
  if (!websiteFor && $("#website").value.trim()) websiteFor = $("#company").value.trim() || null;
}
window.addEventListener("pageshow", rememberWebsiteOwner);
$("#company").addEventListener("focus", rememberWebsiteOwner);

// Clears the website if it was entered for a different company name.
function forgetStaleWebsite() {
  const name = $("#company").value.trim();
  if (!$("#website").value.trim()) return;
  if (!websiteFor) {
    websiteFor = name; // typed (or autofilled by the browser) before any name
  } else if (websiteFor !== name) {
    $("#website").value = "";
    websiteFor = null;
    setLookup("");
  }
}

// A name the user chose to keep as typed after a "Did you mean…?" (a niche company the
// model mistook for a misspelling). It isn't looked up again; its website is asked for.
let keptName = null;

function setLookup(text, tone = "", choices = [], onChoose = (match) => useWebsite(match, choices)) {
  const box = $("#website-lookup");
  box.replaceChildren();
  box.className = `lookup ${tone}`;
  if (text) box.append(element("span", "", text));
  for (const match of choices) {
    const choice = element("button", "choice", `${match.company} · ${match.website}`);
    choice.type = "button";
    choice.addEventListener("click", () => onChoose(match));
    box.append(choice);
  }
}

// "Did you mean Datadog?" for "Datadg": picking it fixes the name and fills the website;
// "Keep" researches the name as typed, once its website is entered.
function suggestSpelling(name, suggestions) {
  setLookup(`We couldn't find “${name}”. Did you mean:`, "ask", suggestions, (match) => {
    $("#company").value = match.company;
    keptName = null;
    useWebsite(match, [match]);
  });
  const keep = element("button", "choice keep", `Keep “${name}”`);
  keep.type = "button";
  keep.addEventListener("click", () => {
    keptName = name;
    setLookup(`Keeping “${name}”. Enter its website, then press Research.`, "warn");
    $("#website").focus();
  });
  $("#website-lookup").append(keep);
}

function useWebsite(match, matches, next = "") {
  $("#website").value = match.website;
  websiteFor = $("#company").value.trim();
  const others = matches.length > 1 ? " Pick another below if that's the wrong company." : " Change it if that's the wrong company.";
  const note = `✓ Found ${match.website}: we opened it and it mentions “${websiteFor}”.${others}${next}`;
  setLookup(note, "ok", matches.length > 1 ? matches : []);
}

// Looks up the website for the typed name. `next` is added to the message when a site
// is filled in (e.g. what to do now). Returns once the field is filled or a choice shown.
async function lookUpWebsite(next = "") {
  const name = $("#company").value.trim();
  if (!name || $("#website").value.trim() || name === keptName) return;
  const request = ++lookupRequest;
  setLookup("Finding the website…", "busy");
  let matches = [];
  let suggestions = [];
  try {
    const response = await fetch(`/api/website?${new URLSearchParams({ company: name })}`);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error);
    matches = body.matches;
    suggestions = body.did_you_mean || [];
  } catch (error) {
    if (request === lookupRequest) setLookup(error.message || "Couldn't look up the website. Please enter it.", "warn");
    return;
  }
  if (request !== lookupRequest || $("#company").value.trim() !== name) return; // outdated
  if (matches.length === 0 && suggestions.length > 0) {
    suggestSpelling(name, suggestions);
  } else if (matches.length === 0) {
    setLookup(`Couldn't find a website for “${name}”. Please enter it.`, "warn");
    $("#website").focus();
  } else if (matches.length === 1) {
    useWebsite(matches[0], matches, next);
  } else {
    setLookup(`Several companies are called “${name}”. Which one?`, "ask", matches);
  }
}

$("#company").addEventListener("change", () => {
  forgetStaleWebsite();
  lookUpWebsite();
});

$("#website").addEventListener("input", () => {
  websiteFor = $("#website").value.trim() ? $("#company").value.trim() : null;
  setLookup("");
});

$("#research-example").addEventListener("click", () => {
  $("#company").value = "Datadog";
  $("#website").value = "";
  lookUpWebsite();
  $("#research-button").focus();
});

$("#discover-example").addEventListener("click", () => {
  $("#industry").value = "B2B SaaS";
  $("#location").value = "Minnesota Twin Cities";
  $("#size").value = "51-200";
  $("#discover-button").focus();
});

// ----- Results -----

function showBrief({ company, html, markdown, sources }) {
  briefSources = sources;
  const result = $("#result");
  result.replaceChildren();
  const toolbar = document.createElement("div");
  toolbar.className = "toolbar";
  const download = document.createElement("a");
  download.className = "button";
  download.textContent = "Download brief";
  download.download = `${company.replace(/[^a-z0-9]+/gi, "-")}-brief.md`;
  download.href = URL.createObjectURL(new Blob([markdown], { type: "text/markdown" }));
  const copy = document.createElement("button");
  copy.type = "button";
  copy.textContent = "Copy text";
  copy.addEventListener("click", async () => {
    await navigator.clipboard.writeText(markdown);
    copy.textContent = "Copied ✓";
    setTimeout(() => (copy.textContent = "Copy text"), 2000);
  });
  toolbar.append(download, copy);
  const brief = document.createElement("div");
  brief.className = "brief";
  brief.innerHTML = html; // sanitized on the server: escaped text, https links only
  result.append(toolbar, brief);
  result.hidden = false;
  result.scrollIntoView({ behavior: "smooth", block: "start" });
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function externalLink(url, text) {
  const anchor = element("a", "", text);
  anchor.href = url;
  anchor.target = "_blank";
  anchor.rel = "noopener noreferrer";
  return anchor;
}

// How each "Sort by" option orders companies. Unknown values go last; ties keep the
// best-match order. Local companies always come first (see renderCompanies).
const SORTS = {
  best: { label: "Best match", key: () => 0 },
  closest: { label: "Closest first", key: (c) => c.distance_miles },
  smallest: { label: "Smallest first", key: (c) => c.size_value },
  largest: { label: "Largest first", key: (c) => (c.size_value == null ? null : -c.size_value) },
  mentions: { label: "Most mentioned", key: (c) => -c.named_in.length },
};

function sortedCompanies(companies, sortName) {
  const key = SORTS[sortName].key;
  const rank = (company) => key(company) ?? Infinity;
  return companies
    .map((company, index) => ({ company, index }))
    .sort((a, b) =>
      a.company.group - b.company.group ||
      rank(a.company) - rank(b.company) ||
      a.index - b.index)
    .map(({ company }) => company);
}

function renderCompanies(list, companies, sortName, headings) {
  list.replaceChildren();
  const sorted = sortedCompanies(companies, sortName);
  // Sources are numbered in the order the cards show them, so [1], [2]… run top to
  // bottom whatever the sort (internal ids looked random).
  const numbers = new Map();
  const numberFor = (source) => {
    if (!numbers.has(source.url)) numbers.set(source.url, numbers.size + 1);
    return numbers.get(source.url);
  };
  sorted.forEach((company, index) => {
    if (index > 0 && company.group !== sorted[index - 1].group) {
      list.append(element("li", "group-heading", headings[company.group]));
    }
    list.append(companyCard(company, numberFor));
  });
}

function showCompanies({ criteria, headings, companies, note }) {
  const result = $("#result");
  result.replaceChildren();
  if (companies.length === 0) {
    result.append(
      element("h2", "", "No companies found"),
      element("p", "", "The web sources didn't name companies matching this. Try a broader industry (e.g. “software”) or a larger area (e.g. “Minnesota”)."),
    );
    result.hidden = false;
    return;
  }
  result.append(
    element("h2", "", `${companies.length} companies: ${criteria}`),
    element("p", "muted", "Pick one to research. [Numbers] link to sources; ≈ marks an AI estimate where the sources didn't say."),
  );
  if (note) result.append(element("p", "notice", note));

  const controls = element("div", "sort-controls");
  const label = element("label", "", "Sort by");
  label.htmlFor = "sort";
  const select = element("select");
  select.id = "sort";
  for (const [name, sort] of Object.entries(SORTS)) {
    const option = element("option", "", sort.label);
    option.value = name;
    select.append(option);
  }
  controls.append(label, select);
  result.append(controls);

  const list = element("ol", "companies");
  select.addEventListener("change", () => renderCompanies(list, companies, select.value, headings));
  renderCompanies(list, companies, "best", headings);
  result.append(list);
  result.hidden = false;
}

function companyCard(company, numberFor) {
  const card = element("li", "company");
  const heading = element("div", "company-heading");
  heading.append(element("h3", "", company.name));
  const ok = company.site_status === "confirmed";
  const badge = element("span", `badge ${ok ? "ok" : "warn"}`, company.site_label.replace(/^[✓⚠] /, ""));
  heading.append(withTip(badge, SITE_TIPS[company.site_status]));
  card.append(heading);
  if (company.website) card.append(externalLink(company.website, company.website.replace("https://", "")));

  const facts = element("dl", "facts");
  // A fact is either sourced (shown with its source numbers) or an AI estimate (≈).
  const fact = (value, isEstimate) => {
    const detail = element("dd");
    if (!value) {
      detail.append("Not found");
    } else if (isEstimate) {
      detail.append(withTip(element("span", "estimate", "≈"), AI_ESTIMATE_TIP), ` ${value}`);
    } else {
      detail.append(value, " ");
      for (const source of company.named_in) {
        const cite = externalLink(source.url, `[${numberFor(source)}]`);
        cite.className = "citation";
        cite.dataset.tip = `${source.title} (${new URL(source.url).hostname.replace("www.", "")}). Click to open.`;
        detail.append(cite);
      }
    }
    return detail;
  };
  const add = (term, detail, notes = []) => {
    for (const [text, tipText] of notes) detail.append(" · ", withTip(element("span", "note", text), tipText));
    facts.append(element("dt", "", term), detail);
  };
  const doesNotes = company.maybe_services ? [["may be a services firm", MAYBE_SERVICES_TIP]] : [];
  add("What it does", fact(company.does, company.does_is_ai), doesNotes);
  const locationNotes = [];
  if (company.distance_miles != null) {
    const miles = company.distance_miles;
    locationNotes.push([miles < 5 ? "under 5 mi away" : `${miles.toLocaleString()} mi away`, DISTANCE_TIP]);
  }
  if (company.area_label) locationNotes.push([company.area_label, OUTSIDE_AREA_TIP]);
  add("Based in", fact(company.location, company.location_is_ai), locationNotes);
  const sizeNotes = company.size_label ? [[company.size_label, SIZE_TIPS[company.size_fit]]] : [];
  add("Employees", fact(company.employees, company.employees_is_ai), sizeNotes);
  card.append(facts);

  const sources = element("p", "named-in", "Named in: ");
  company.named_in.forEach((source, index) => {
    if (index) sources.append("; ");
    const sourceLink = externalLink(source.url, source.title);
    sourceLink.dataset.tip = `${source.title} (${new URL(source.url).hostname.replace("www.", "")})`;
    sources.append(sourceLink);
  });
  card.append(sources);

  if (company.research_website) {
    const button = element("button", "primary small", `Research ${company.name} →`);
    button.type = "button";
    button.addEventListener("click", () => {
      showTab("research");
      $("#company").value = company.name;
      $("#website").value = company.research_website;
      setLookup("");
      $("#research-form").requestSubmit();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
    card.append(button);
  } else {
    card.append(element("p", "muted small", "Research needs a confirmed website, so it isn't offered here."));
  }
  return card;
}

// ----- Hover previews -----
// Hover (or keyboard focus) shows a preview; clicking acts. On touch screens, which
// can't hover, the first tap on a citation shows the preview and the second opens it.

const canHover = window.matchMedia("(hover: hover)").matches;
const tip = element("div", "tip");
tip.id = "tip";
tip.setAttribute("role", "tooltip");
tip.hidden = true;
document.body.append(tip);
let tipTarget = null;
let briefSources = {};

const STAGE_TIPS = {
  "Reading the company's website": "Reading its homepage, about, partners, and contact pages, so we research the right company.",
  "Planning the searches": "Choosing what to search for: products, finances, news, deals, and people.",
  "Searching the web": "Running several web searches at the same time.",
  "Choosing the best sources": "Keeping the most relevant pages, preferring the company's own and recent ones.",
  "Reading the sources": "Reading the full text of the chosen pages.",
  "Understanding the business": "An AI analyst finds what the company does and how it makes money, with sources.",
  "Checking the finances": "An AI analyst collects reported figures and keeps them apart from estimates.",
  "Looking for news and deals": "An AI analyst finds recent news, acquisitions, and partnerships, with dates.",
  "Finding the right people": "An AI analyst finds leaders and official ways to reach the company.",
  "Writing the brief": "An AI writer turns the sourced facts into the brief.",
  "Checking every claim has a source": "Removes anything without a source and any number not found in a source.",
  "Fact-checking claims against their sources": "An AI fact-checker reads each claim's cited sources and removes claims they don't support.",
  "Formatting": "Adding the source list and freshness warnings.",
  "Reading company lists": "Reading the top pages that list companies.",
  "Collecting companies": "An AI lists every company the sources name.",
  "Shortlisting": "Removing duplicates and obvious consultancies, keeping the most promising.",
  "Estimating location and size": "An AI estimates where each company is based and how big it is, where the sources didn't say.",
  "Waiting for the AI's per-minute limit": "The free AI plan allows a limited number of requests per minute, so this waits a few seconds instead of failing.",
  "Checking what each company does": "An AI checks whether each one sells its own software or provides services.",
  "Finding websites": "An AI suggests homepages for companies that have none.",
  "Visiting websites": "Opening each website to confirm it's the right company.",
};

const SITE_TIPS = {
  confirmed: "We opened this website and found the company's name on it.",
  blocked: "The site refused our automatic visit. It may still be right: open it to check.",
  unreachable: "The site didn't open when we tried. It may be down or have moved.",
  redirected: "This website now sends visitors to another company's site, which often means it was acquired.",
  name_not_on_page: "We found a website, but it didn't mention this company, so it isn't shown.",
  missing: "No source listed a website, and we couldn't confirm one.",
};

const SIZE_TIPS = {
  in_range: "The company's size overlaps the range you picked.",
  outside_range: "The company's size is outside the range you picked. It's still listed in case it's useful.",
};

const AI_ESTIMATE_TIP =
  "Estimated by AI from general knowledge; no source stated this. It may be out of date, so check the company's website if it matters.";
const DISTANCE_TIP =
  "Straight-line distance from the center of your location to the company's headquarters city, from the AI's estimate of where it is based.";
const OUTSIDE_AREA_TIP =
  "The AI estimates this company is based elsewhere (it may only have an office or partners here), so it's ranked lower. Companies in another country are ranked lowest.";
const MAYBE_SERVICES_TIP =
  "The AI couldn't tell whether this company sells its own software or mainly provides services.";

function withTip(node, text) {
  node.dataset.tip = text;
  node.tabIndex = 0;
  return node;
}

function citationPreview(target) {
  const source = briefSources[target.dataset.source];
  const nodes = [element("strong", "tip-title", source.title)];
  const meta = [source.site, source.details].filter(Boolean).join(" · ");
  nodes.push(element("div", "tip-meta", meta));
  if (target.dataset.quote) {
    nodes.push(element("div", "tip-label", "From this source:"));
    nodes.push(element("blockquote", "tip-quote", target.dataset.quote));
  }
  if (canHover) {
    nodes.push(element("div", "tip-hint", "Click to open the source ↗"));
  } else {
    nodes.push(externalLink(source.url, "Open the source ↗"));
  }
  return nodes;
}

function showTip(target) {
  if (target.classList.contains("citation") && briefSources[target.dataset.source]) {
    tip.replaceChildren(...citationPreview(target));
  } else if (target.dataset.tip) {
    tip.replaceChildren(target.dataset.tip);
  } else {
    return;
  }
  tipTarget = target;
  target.setAttribute("aria-describedby", "tip");
  tip.classList.toggle("interactive", !canHover);
  tip.hidden = false;
  const box = target.getBoundingClientRect();
  const width = Math.min(360, window.innerWidth - 16);
  tip.style.width = `${width}px`;
  const left = Math.max(8, Math.min(box.left, window.innerWidth - width - 8));
  tip.style.left = `${left}px`;
  const below = box.bottom + 8;
  const fitsBelow = below + tip.offsetHeight < window.innerHeight - 8;
  tip.style.top = `${fitsBelow ? below : Math.max(8, box.top - tip.offsetHeight - 8)}px`;
}

function hideTip() {
  tipTarget?.removeAttribute("aria-describedby");
  tipTarget = null;
  pinned = false;
  tip.hidden = true;
}

const tipTargetOf = (event) => event.target.closest?.(".citation, [data-tip]");

// How previews open and close:
// - hover: opens after 1 second, closes when the mouse leaves;
// - click: opens at once and stays open ("pinned") until a click elsewhere, Escape, or
//   scrolling. A click never closes a preview, so clicking again always shows it;
// - keyboard focus (Tab): opens at once, closes when focus moves on.
const HOVER_DELAY_MS = 1000;
let hoverTimer = null;
let pinned = false;

document.addEventListener("mouseover", (event) => {
  const target = tipTargetOf(event);
  if (!canHover || !target || target === tipTarget || pinned) return;
  clearTimeout(hoverTimer);
  hoverTimer = setTimeout(() => showTip(target), HOVER_DELAY_MS);
});
document.addEventListener("mouseout", (event) => {
  const target = tipTargetOf(event);
  if (!canHover || !target || target.contains(event.relatedTarget)) return;
  clearTimeout(hoverTimer);
  if (!pinned && target === tipTarget) hideTip();
});
document.addEventListener("focusin", (event) => {
  const target = tipTargetOf(event);
  // Only keyboard focus: a mouse click also focuses, and is handled by "click" below.
  if (target && target.matches(":focus-visible")) showTip(target);
});
document.addEventListener("focusout", (event) => {
  if (!pinned && tipTargetOf(event) && !tip.contains(event.relatedTarget)) hideTip();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") hideTip();
});
window.addEventListener("scroll", hideTip, { passive: true });
// Emails and phone numbers in a brief copy themselves when clicked. Runs before the
// preview handler below (capture), so the preview then shows "Copied ✓".
const COPY_TIP = "Click to copy";
document.addEventListener(
  "click",
  async (event) => {
    const button = event.target.closest?.("button.copy");
    if (!button) return;
    let copied = true;
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
    } catch {
      copied = false; // e.g. a browser that blocks clipboard access
    }
    button.dataset.tip = copied ? "Copied ✓" : "Couldn't copy. Select the text and copy it instead.";
    showTip(button);
    setTimeout(() => {
      button.dataset.tip = COPY_TIP;
      if (tipTarget === button) hideTip();
    }, 1500);
  },
  { capture: true },
);

document.addEventListener("click", (event) => {
  const target = tipTargetOf(event);
  if (target && (!canHover || !target.closest("a"))) {
    // Touch screens: the first tap on a citation previews it; the next tap follows the link.
    if (!canHover && target === tipTarget && target.closest("a")) return;
    if (!canHover || !target.closest("a")) event.preventDefault();
    clearTimeout(hoverTimer);
    showTip(target);
    pinned = true;
  } else if (!tip.contains(event.target)) {
    hideTip();
  }
});

// ----- Accounts and uses left -----
// Sign-in happens between the page and Supabase; the server only checks the token we send.

let auth = null; // Supabase's sign-in client, when the server has sign-in settings
let accessToken = null;
let uses = null; // the latest /api/limits answer
let usesTimer = null;

function signedInHeaders() {
  return accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
}

function clockTime(iso) {
  return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function showUses() {
  const line = $("#uses");
  line.classList.toggle("empty", Boolean(uses && uses.left === 0));
  if (!uses) {
    line.textContent = "";
    return;
  }
  if (uses.error) {
    line.textContent = uses.error;
    return;
  }
  const who = uses.signed_in ? "" : "Guest: ";
  const next = uses.next_back_at;
  let text;
  if (uses.left === 0) {
    const minutes = Math.max(1, Math.ceil((new Date(next) - Date.now()) / 60000));
    text = `${who}No uses left this hour. Next one back at ${clockTime(next)} (in ${minutes} min).`;
  } else {
    text = `${who}${uses.left} of ${uses.allowed} uses left this hour`;
    if (next) text += ` · next one back at ${clockTime(next)}`;
  }
  line.replaceChildren(text, " ");
  const note = document.createElement("span");
  note.className = "note";
  note.textContent = "(a brief or a company search is one use)";
  line.append(note);
  if (!uses.signed_in && auth) {
    const signIn = document.createElement("button");
    signIn.type = "button";
    signIn.className = "link-button";
    signIn.textContent = `Sign in for ${uses.signed_in_allowed} an hour`;
    signIn.addEventListener("click", () => openSignIn());
    line.append(" · ", signIn);
  }
}

async function refreshUses() {
  try {
    const response = await fetch("/api/limits", { headers: signedInHeaders() });
    const body = await response.json();
    uses = response.ok ? body : { error: body.error || "Couldn't load your remaining uses." };
  } catch {
    uses = { error: "Couldn't load your remaining uses." };
  }
  showUses();
  // Keep "in N min" current, and fetch again when the next use comes back.
  clearInterval(usesTimer);
  if (uses.next_back_at) {
    usesTimer = setInterval(() => {
      if (Date.now() >= new Date(uses.next_back_at)) refreshUses();
      else showUses();
    }, 30000);
  }
}

function showAccount(session) {
  const email = session?.user?.email;
  $("#account-email").textContent = email ? `Signed in as ${email}` : "";
  $("#account-email").hidden = !email;
  $("#sign-in-button").hidden = !auth || Boolean(session);
  $("#sign-out-button").hidden = !session;
}

function signInMessage(text, isError = false) {
  const box = $("#sign-in-message");
  box.textContent = text;
  box.classList.toggle("error", isError);
  box.hidden = !text;
}

const VIEW_TITLES = {
  "sign-in": "Sign in",
  "sign-up": "Create an account",
  "new-password": "Set a new password",
};

// The dialog's views: signing in, creating an account, or setting a new password.
function showView(view) {
  $("#sign-in-choices").hidden = view === "new-password";
  $("#sign-in-form").hidden = view !== "sign-in";
  $("#sign-up-form").hidden = view !== "sign-up";
  $("#new-password-form").hidden = view !== "new-password";
  $("#sign-in-title").textContent = VIEW_TITLES[view];
  signInMessage("");
  const firstBox = { "sign-in": "#sign-in-email", "sign-up": "#sign-up-email" }[view];
  if (firstBox) $(firstBox).focus();
}

for (const link of document.querySelectorAll("[data-view]")) {
  link.addEventListener("click", () => showView(link.dataset.view));
}

function openSignIn(view = "sign-in") {
  if (uses) {
    $("#signed-in-uses").textContent = uses.signed_in_allowed;
    if (!uses.signed_in) $("#guest-uses").textContent = uses.allowed;
  }
  $("#sign-in-dialog").showModal();
  showView(view);
}

// Runs a Supabase sign-in call, showing its error in the dialog, or `done` on success.
async function tryAuth(call, done) {
  signInMessage("Working…");
  const { error } = await call();
  if (error) signInMessage(error.message, true);
  else if (done) signInMessage(done);
  else $("#sign-in-dialog").close();
}

function emailEntered(input = $("#sign-in-email")) {
  const email = input.value.trim();
  if (!email) {
    signInMessage("Enter your email first.", true);
    input.focus();
  }
  return email;
}

function passwordEntered(input) {
  const password = input.value;
  if (password.length < 8) {
    signInMessage("Enter a password of at least 8 characters.", true);
    input.focus();
    return null;
  }
  return password;
}

const backHere = () => ({ emailRedirectTo: location.origin });

for (const button of document.querySelectorAll("[data-provider]")) {
  button.addEventListener("click", () =>
    tryAuth(() =>
      auth.auth.signInWithOAuth({
        provider: button.dataset.provider,
        options: { redirectTo: location.origin },
      }),
    ),
  );
}

$("#sign-in-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const email = emailEntered();
  if (!email) return;
  const password = $("#sign-in-password").value;
  if (!password) {
    signInMessage("Enter your password, or use “Email me a sign-in link instead”.", true);
    $("#sign-in-password").focus();
    return;
  }
  tryAuth(() => auth.auth.signInWithPassword({ email, password }));
});

$("#sign-up-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const email = emailEntered($("#sign-up-email"));
  const password = email && passwordEntered($("#sign-up-password"));
  if (!password) return;
  if ($("#sign-up-confirm").value !== password) {
    signInMessage("The two passwords don't match.", true);
    $("#sign-up-confirm").focus();
    return;
  }
  signInMessage("Working…");
  const { data, error } = await auth.auth.signUp({ email, password, options: backHere() });
  if (error) signInMessage(error.message, true);
  else if (data.session) $("#sign-in-dialog").close(); // signed in straight away
  else signInMessage("Check your email and click the link to confirm your account.");
});

$("#email-link").addEventListener("click", () => {
  const email = emailEntered();
  if (!email) return;
  tryAuth(
    () => auth.auth.signInWithOtp({ email, options: backHere() }),
    "Check your email for a sign-in link.",
  );
});

$("#forgot-password").addEventListener("click", () => {
  const email = emailEntered();
  if (!email) return;
  tryAuth(
    () => auth.auth.resetPasswordForEmail(email, { redirectTo: location.origin }),
    "Check your email for a link to set a new password.",
  );
});

$("#new-password-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const password = passwordEntered($("#new-password"));
  if (password) {
    tryAuth(() => auth.auth.updateUser({ password }), "Your new password is saved.");
  }
});

$("#sign-in-button").addEventListener("click", () => openSignIn());
$("#sign-out-button").addEventListener("click", () => auth.auth.signOut());

// Only offer Google or GitHub once they're switched on in Supabase, so a button never
// leads to "provider is not enabled".
async function showSwitchedOnProviders(settings) {
  const buttons = [...document.querySelectorAll("[data-provider]")];
  let switchedOn = {};
  try {
    const response = await fetch(`${settings.supabase_url}/auth/v1/settings`, {
      headers: { apikey: settings.supabase_key },
    });
    switchedOn = (await response.json()).external || {};
  } catch {
    // Can't tell: hide them rather than offer a button that may fail.
  }
  for (const button of buttons) button.hidden = !switchedOn[button.dataset.provider];
  const anyShown = buttons.some((button) => !button.hidden);
  $(".provider-buttons").hidden = !anyShown;
  $(".divider").hidden = !anyShown;
}

async function setUpAccounts() {
  let settings = {};
  try {
    settings = await (await fetch("/api/settings")).json();
  } catch {
    // No sign-in settings: everyone uses the app as a guest.
  }
  if (settings.supabase_url && settings.supabase_key && window.supabase) {
    auth = window.supabase.createClient(settings.supabase_url, settings.supabase_key);
    showSwitchedOnProviders(settings);
    auth.auth.onAuthStateChange((event, session) => {
      // Fires on page load, sign-in, sign-out, and each automatic token refresh.
      accessToken = session?.access_token ?? null;
      showAccount(session);
      if (event === "PASSWORD_RECOVERY") openSignIn("new-password");
      if (event !== "TOKEN_REFRESHED") refreshUses();
    });
  } else {
    showAccount(null);
    refreshUses();
  }
}

setUpAccounts();
