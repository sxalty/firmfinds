// FirmFinds: tabs, forms, live progress, and results.
// The server streams events (step, brief, companies, error, done); see web.py.

const $ = (selector) => document.querySelector(selector);

// ----- Tabs -----

const tabs = {
  research: $("#tab-research"),
  discover: $("#tab-discover"),
  jobs: $("#tab-jobs"),
  ask: $("#tab-ask"),
};
const panels = {
  research: $("#panel-research"),
  discover: $("#panel-discover"),
  jobs: $("#panel-jobs"),
  ask: $("#panel-ask"),
  // Not a tab since 2026-11-17: only the new home page (/new) shows it (home.js).
  prep: $("#panel-prep"),
};
const tabOrder = Object.keys(tabs);
const toolOrder = Object.keys(panels); // the tabs' tools and Prep for a job
// Each tool has its own address, so links, Back, and search engines can reach it. The titles
// match the ones the server sends for these addresses (TOOL_PAGES in web/app.py).
const tabAddresses = {
  research: "/",
  discover: "/companies",
  jobs: "/jobs",
  ask: "/ask",
};
const tabTitles = {
  research: "FirmFinds: Free Company Research with Cited Sources",
  discover: "Find Companies by Industry and Location | FirmFinds",
  jobs: "Find Remote Jobs and Research the Employer | FirmFinds",
  ask: "Ask Your Company Briefs | FirmFinds",
};
const tabAt = (path) => tabOrder.find((name) => tabAddresses[name] === path) ?? "research";
let currentTab = tabAt(location.pathname);
// About, Privacy and Terms, or the new home page (/new), when this address is one of them.
let contentPage = $("#page-content");
const contentPageAddress = location.pathname; // used only while contentPage is showing
const contentAddresses = ["/about", "/legal", "/new"];
// The new home page, the one page with Prep for a job (home.js).
const onHomePage = () => contentPage?.classList.contains("home-page") === true;
let briefCompany = ""; // of the brief in the Research tab, for the browser tab's title
let packTitle = ""; // of the pack in the Prep tab ("Intern at Acme"), likewise

function showTab(name) {
  // Research or Jobs at… on a saved card, or an empty list's button
  if (onSavedPage || onSettingsPage || contentPage) return goTo(tabAddresses[name]);
  currentTab = name;
  if (location.pathname !== tabAddresses[name] && !atSignInAddress())
    history.pushState({}, "", tabAddresses[name]);
  selectTab(tabs, panels, name);
  showOutline();
}

// After a tab's name, so every run can be followed from any tab (2026-11-12): a
// spinner while it works, then a tick that stays until its next run if it found something.
// Screen readers hear "working" and "done".
function showTabWorking(name) {
  outputs[name].note.replaceChildren(" ", spinner(), element("span", "visually-hidden", "working"));
}

function showTabDone(name, done) {
  const tick = element("span", "tab-tick", "✓");
  tick.setAttribute("aria-hidden", "true");
  outputs[name].note.replaceChildren(
    ...(done ? [" ", tick, element("span", "visually-hidden", "done")] : []),
  );
}

// Click a tab to open it; the arrow keys move between tabs, as screen readers expect.
function tabKeys(group, show) {
  const order = Object.keys(group);
  for (const [name, tab] of Object.entries(group)) {
    tab.addEventListener("click", (event) => {
      // Tabs are links: Ctrl-click still opens one in a new browser tab.
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      show(name);
    });
    tab.addEventListener("keydown", (event) => {
      if (event.key === " ") event.preventDefault(); // a link would scroll the page
      if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
        const step = event.key === "ArrowRight" ? 1 : -1;
        const other = order[(order.indexOf(name) + step + order.length) % order.length];
        show(other);
        group[other].focus();
      }
    });
  }
}

tabKeys(tabs, showTab);

// Marks `name` as the open tab of `group` and shows only its panel.
function selectTab(group, groupPanels, name) {
  for (const [key, tab] of Object.entries(group)) {
    const selected = key === name;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    groupPanels[key].hidden = !selected;
  }
}

// ----- The Saved page (/saved) -----
// (2026-10-31): the same page with two tabs, Saved jobs and Saved companies, opened
// from Menu → Saved. The address changes, so Back works and /saved can be bookmarked.

const savedTabs = { jobs: $("#tab-saved-jobs"), companies: $("#tab-saved-companies") };
const savedPanels = { jobs: $("#panel-saved-jobs"), companies: $("#panel-saved-companies") };
const mainTabs = $("#main > .tabs:not(#saved-tabs)");
let onSavedPage = location.pathname === "/saved";
let onSettingsPage = location.pathname === "/settings";
// The sign-in pop-up's two addresses. It opens over whatever page is showing.
const signInAddresses = { "sign-in": "/sign-in", "sign-up": "/create-account" };
const atSignInAddress = () => Object.values(signInAddresses).includes(location.pathname);
let savedTab = "jobs";

function showSavedTab(name) {
  savedTab = name;
  selectTab(savedTabs, savedPanels, name);
}

tabKeys(savedTabs, showSavedTab);

// Shows the main page, the Saved page, or Settings, whichever the address names.
function showPage() {
  if (contentPage) return showOutline(); // it's already showing, in place of the tabs
  mainTabs.hidden = onSavedPage || onSettingsPage;
  $("#saved-tabs").hidden = !onSavedPage;
  $("#settings-page").hidden = !onSettingsPage;
  if (onSettingsPage) {
    for (const panel of [...Object.values(panels), ...Object.values(savedPanels)])
      panel.hidden = true;
    settingsStatus("");
    showSettings();
    showOutline();
  } else if (onSavedPage) {
    for (const panel of Object.values(panels)) panel.hidden = true;
    showSavedTab(savedTab);
    savedJobs.show();
    savedCompanies.show();
    showOutline();
  } else {
    for (const panel of Object.values(savedPanels)) panel.hidden = true;
    showTab(currentTab);
  }
}

// Names the open brief in the browser tab, so several open tabs can be told apart.
function showPageTitle() {
  if (onHomePage() && !outputs.prep.result.hidden && packTitle)
    return void (document.title = `${packTitle} · FirmFinds`);
  if (contentPage) return; // the server's title for this page stays
  const briefOpen = currentTab === "research" && !outputs.research.result.hidden;
  if (onSavedPage) document.title = "Saved · FirmFinds";
  else if (onSettingsPage) document.title = "Settings · FirmFinds";
  else
    document.title =
      briefOpen && briefCompany ? `${briefCompany} · FirmFinds` : tabTitles[currentTab];
}

// The address of the page showing, even with the sign-in pop-up's address in the bar.
function currentPageAddress() {
  if (contentPage) return contentPageAddress;
  if (onSavedPage) return "/saved";
  return onSettingsPage ? "/settings" : tabAddresses[currentTab];
}

// Shows whatever the address names.
function followAddress() {
  if (atSignInAddress()) return showSignInPopup();
  // Back from the sign-in pop-up: the page behind it never changed.
  const backFromPopup = signInOver === location.pathname;
  signInOver = null;
  if (signInDialog.open) signInDialog.close();
  if (backFromPopup) return;
  if (contentAddresses.includes(location.pathname)) return location.reload();
  contentPage?.remove();
  contentPage = null;
  onSavedPage = location.pathname === "/saved";
  onSettingsPage = location.pathname === "/settings";
  if (!onSavedPage && !onSettingsPage) currentTab = tabAt(location.pathname);
  showPage();
}

function goTo(path) {
  history.pushState({}, "", path);
  followAddress();
  window.scrollTo({ top: 0 });
}

window.addEventListener("popstate", followAddress);

// The title goes back to the main page from anywhere else, and to the top on the main page.
$("#home-link").addEventListener("click", (event) => {
  event.preventDefault();
  if (location.pathname !== "/") goTo("/");
  else window.scrollTo({ top: 0, behavior: "smooth" });
});

// ----- Talking to the server -----

const ASLEEP =
  "Couldn't reach FirmFinds. It may be waking up, which takes about a minute. Please try again soon.";
const OFFLINE = "Couldn't reach FirmFinds. Check your connection, then try again.";
const CUT_OFF =
  "The connection to FirmFinds dropped before this finished. Please try again in a minute.";
const STILL_RUNNING = "This search is still running. Please wait for it to finish, then try again.";

// The server's refusal as an Error: its own message, else `fallback`, with the status.
async function refusal(response, fallback) {
  const body = await response.json().catch(() => ({}));
  return Object.assign(new Error(body.error || fallback), { status: response.status });
}

// A signed-in request whose answer is JSON. A refused one throws refusal(); an error with
// no status means the server couldn't be reached.
async function requestJson(path, options = {}, fallback = ASLEEP) {
  const response = await fetch(path, {
    ...options,
    headers: { ...signedInHeaders(), ...options.headers },
  });
  if (!response.ok) throw await refusal(response, fallback);
  return response.json().catch(() => ({}));
}

// ----- Streaming a run -----

async function streamRun(url, handlers) {
  const response = await fetch(url, { headers: signedInHeaders() });
  if (!response.ok) throw await refusal(response, ASLEEP);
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

// ----- Each tab's progress, error, and result -----
// Every tab has its own copy of these, so a job search while a brief is running, or
// after it, never replaces the brief.

function spinner() {
  const icon = element("span", "spinner");
  icon.setAttribute("aria-hidden", "true");
  return icon;
}

function stepTime({ startedAt, endedAt }) {
  const seconds = Math.round(((endedAt ?? Date.now()) - startedAt) / 1000);
  if (seconds < 1) return "<1s";
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

class RunOutput {
  constructor(name) {
    this.name = name;
    const parts = $("#run-output").content.cloneNode(true);
    this.status = parts.querySelector(".status");
    this.title = parts.querySelector(".status-title");
    this.toggle = parts.querySelector(".progress-toggle");
    this.progress = parts.querySelector(".progress");
    this.meter = parts.querySelector(".status-meter");
    this.count = parts.querySelector(".status-count");
    this.announcer = parts.querySelector(".status-announce");
    this.error = parts.querySelector(".error-box");
    this.result = parts.querySelector(".result");
    this.progress.id = `${name}-progress`;
    this.result.id = `${name}-result`;
    this.toggle.setAttribute("aria-controls", this.progress.id);
    this.toggle.addEventListener("click", () => this.showSteps(this.progress.hidden));
    panels[name].append(parts);
    this.note = element("span", "tab-note");
    tabs[name]?.append(this.note); // Prep for a job has no tab
    this.stages = new Map(); // stage label -> { started, finished, failed, element, ... }
    this.totalSteps = 0;
    this.timer = null;
    this.started = 0;
    this.running = false;
  }

  seconds() {
    return Math.round((Date.now() - this.started) / 1000);
  }

  showSteps(open) {
    this.progress.hidden = !open;
    this.toggle.setAttribute("aria-expanded", String(open));
    this.toggle.textContent = open ? "Hide the steps" : "Show the steps";
  }

  start(title) {
    if (this.name === "research") briefOutlineSections = [];
    if (this.name === "prep") packOutlineSections = [];
    this.stages.clear();
    this.totalSteps = 0;
    this.progress.replaceChildren();
    this.meter.hidden = true;
    this.showSteps(true);
    this.toggle.hidden = true;
    this.status.hidden = false;
    this.error.hidden = true;
    this.result.hidden = true;
    showOutline();
    this.started = Date.now();
    this.title.textContent = title;
    this.announcer.textContent = title;
    this.timer = setInterval(() => this.showStepTimes(), 1000);
  }

  // A wait with no steps to list (Ask): a spinner and what's happening.
  wait(title) {
    this.progress.replaceChildren();
    this.meter.hidden = true;
    this.toggle.hidden = true;
    this.title.replaceChildren(spinner(), ` ${title}`);
    this.announcer.textContent = title;
    this.status.hidden = false;
  }

  // How many steps this run will show, for "Step 5 of 13".
  setTotal(steps) {
    this.totalSteps = steps;
    this.showMeter();
  }

  showMeter() {
    if (!this.totalSteps) return;
    const total = Math.max(this.totalSteps, this.stages.size);
    const finished = [...this.stages.values()].filter((s) => s.finished >= s.started).length;
    this.count.textContent = `Step ${Math.min(finished + 1, total)} of ${total}`;
    this.meter.hidden = false;
  }

  // Each running step's clock. Only the numbers change, so a hover preview stays open.
  showStepTimes() {
    for (const entry of this.stages.values()) {
      if (entry.time && entry.endedAt === null) entry.time.textContent = stepTime(entry);
    }
  }

  // A finished run folds its checklist into one line, so on a phone the result is right
  // below; a failed run keeps it open to show which step went wrong.
  stop(title, fold = false) {
    clearInterval(this.timer);
    for (const stage of this.stages.values()) stage.finished = stage.started;
    this.renderStages();
    this.meter.hidden = true;
    this.announcer.textContent = title;
    if (fold) {
      this.title.textContent = `${title} · ${this.stages.size} steps in ${this.seconds()}s`;
      this.toggle.hidden = false;
      this.showSteps(false);
    } else {
      this.title.textContent = title;
    }
  }

  onStep({ phase, stage, failed }) {
    if (!this.stages.has(stage)) {
      const item = document.createElement("li");
      if (STAGE_TIPS[stage]) withTip(item, STAGE_TIPS[stage]);
      this.progress.append(item);
      this.stages.set(stage, {
        started: 0,
        finished: 0,
        failed: false,
        element: item,
        time: null,
        startedAt: Date.now(),
        endedAt: null,
      });
      this.announcer.textContent = stage;
    }
    const entry = this.stages.get(stage);
    if (phase === "start") entry.started += 1;
    else entry.finished += 1;
    entry.failed ||= failed;
    this.renderStages();
    this.showMeter();
  }

  renderStages() {
    for (const [label, entry] of this.stages) {
      const done = entry.finished >= entry.started;
      const count = entry.started > 1 ? ` (${entry.finished} of ${entry.started})` : "";
      entry.element.className = done ? (entry.failed ? "warn" : "done") : "active";
      const icon = done ? (entry.failed ? "⚠" : "✓") : "";
      const note = entry.failed && done ? " — some results unavailable" : "";
      if (done) entry.endedAt ??= Date.now();
      else entry.endedAt = null;
      entry.element.innerHTML = "";
      const iconSpan = document.createElement("span");
      iconSpan.className = "icon";
      iconSpan.setAttribute("aria-hidden", "true");
      iconSpan.textContent = icon;
      entry.time = element("span", "step-time", stepTime(entry));
      entry.time.setAttribute("aria-hidden", "true");
      entry.element.append(
        iconSpan,
        element("span", "step-label", `${label}${count}${note}`),
        entry.time,
      );
    }
  }

  showError(message) {
    this.error.textContent = message;
    this.error.hidden = false;
  }

  // Empties the result area and shows it, ready for a new result.
  freshResult() {
    this.drewResult = true;
    this.result.replaceChildren();
    this.result.hidden = false;
    return this.result;
  }

  // Scrolls to the result only if its tab is open, so a run elsewhere can't move the page.
  scrollToResult() {
    if (currentTab === this.name || (this.name === "prep" && onHomePage()))
      this.result.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // Disables this tab's button while its run works, and notes on the tab that it's
  // working, then that it finished until the tab is opened.
  setBusy(busy) {
    this.running = busy;
    const button = panels[this.name].querySelector("button[type=submit]");
    button.dataset.label ||= button.textContent;
    button.disabled = busy;
    panels[this.name].querySelector("[data-clear]").disabled = busy;
    button.textContent = busy ? "Working…" : button.dataset.label;
    if (busy) {
      this.drewResult = false;
      showTabWorking(this.name);
    } else {
      showTabDone(this.name, this.drewResult && this.error.hidden);
    }
  }
}

const outputs = Object.fromEntries(toolOrder.map((name) => [name, new RunOutput(name)]));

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

// Says so and returns true while this tab's run is going. A card's Research button submits
// the form from another tab, where the disabled button can't stop it.
function stillRunning(output, form) {
  if (output.running) formError(form, STILL_RUNNING);
  return output.running;
}

async function run(output, form, url, title, doneTitle, handlers) {
  const missing = [...form.querySelectorAll("[required]")].find((input) => !input.value.trim());
  if (missing) {
    const label = form.querySelector(`label[for=${missing.id}]`).textContent;
    formError(form, `Please fill in “${label}”.`, missing);
    missing.focus();
    return;
  }
  formError(form, "");
  output.setBusy(true);
  output.start(title);
  let finished = false;
  let failed = false;
  try {
    await streamRun(url, {
      plan: ({ steps }) => output.setTotal(steps),
      step: (event) => output.onStep(event),
      error: ({ message }) => {
        failed = true;
        output.showError(message);
      },
      ...handlers,
      done: () => (finished = true),
    });
    if (!finished && !failed) output.showError(CUT_OFF);
    output.stop(failed ? "Couldn't finish" : finished ? doneTitle : "Stopped", finished && !failed);
  } catch (error) {
    output.stop("Stopped");
    const started = output.stages.size > 0;
    output.status.hidden = !started;
    // An error with a status is the server's own message; without one, the browser's own
    // wording ("NetworkError…") would mean nothing to a reader.
    const message = error.status ? error.message : started ? CUT_OFF : OFFLINE;
    // Bad input comes back before the run starts, so show it next to the form.
    if (started) output.showError(message);
    else formError(form, message);
  } finally {
    output.setBusy(false);
    refreshUses();
  }
}

$("#research-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  if (stillRunning(outputs.research, form)) return;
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
  const company = form.company.value.trim();
  // A brief from the last 24 hours opens for free instead (2026-10-28: use less
  // Tavily and tokens); "Research again anyway" skips this check once.
  if (form.dataset.researchAgain !== company.toLowerCase()) {
    const recent = await recentBrief(company);
    if (recent) {
      offerRecentBrief(recent);
      return;
    }
  }
  delete form.dataset.researchAgain;
  $("#recent-brief").hidden = true;
  const params = new URLSearchParams({ company: form.company.value, website: form.website.value });
  if (form.dataset.fullResearch === company.toLowerCase()) params.set("full", "true");
  delete form.dataset.fullResearch;
  run(
    outputs.research,
    form,
    `/api/research?${params}`,
    `Researching ${company}`,
    `Brief for ${company} is ready`,
    {
      brief: showBrief,
    },
  );
});

// An update reuses the last brief's overview and people and searches only for what changes
// fast (research/update.py); "Full research" researches everything again.
// Says what an update did and didn't check, so "nothing new" isn't read as "all checked"
// (2026-10-29: "No changes" under it made Full research look pointless).
function updateNotice(company, { since }, nothingNew) {
  const notice = element("div", "notice update-notice");
  const found = nothingNew
    ? "no new results, news, or deals."
    : "new results, news, and deals are marked below.";
  const text = element("p");
  text.append(
    `Updated from your ${savedDate(since)} brief: ${found}`,
    " The overview and people weren't rechecked. Full research checks everything (one use).",
  );
  notice.append(text);
  const full = element("button", "small", "Full research");
  full.type = "button";
  full.addEventListener("click", () => {
    const form = $("#research-form");
    form.company.value = company;
    form.dataset.fullResearch = company.toLowerCase();
    form.dataset.researchAgain = company.toLowerCase(); // no "open the saved brief" offer
    form.requestSubmit();
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
  notice.append(full);
  return notice;
}

const RECENT_HOURS = 24;

async function recentBrief(company) {
  try {
    const items = await pastBriefs().list();
    const age = (item) => Date.now() - new Date(item.savedAt);
    const mine = (item) => !item.example; // the example wasn't researched by this reader
    return (
      items.find(
        (i) =>
          mine(i) &&
          i.company.toLowerCase() === company.toLowerCase() &&
          age(i) < RECENT_HOURS * 3600e3,
      ) || null
    );
  } catch {
    return null; // past briefs unreachable: research as usual
  }
}

function timeAgo(iso) {
  const minutes = Math.max(1, Math.round((Date.now() - new Date(iso)) / 60000));
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  const hours = Math.round(minutes / 60);
  return `${hours} hour${hours === 1 ? "" : "s"} ago`;
}

function offerRecentBrief(recent) {
  const offer = $("#recent-brief");
  const open = element("button", "primary small", "Open it (free)");
  open.type = "button";
  open.addEventListener("click", async () => {
    offer.hidden = true;
    try {
      const brief = await pastBriefs().open(recent);
      if (!brief)
        throw new Error("That brief isn't saved anymore. Press Research to research it again.");
      showBrief(brief);
    } catch (error) {
      formError($("#research-form"), error.message);
    }
  });
  const again = element("button", "small", "Research again anyway");
  again.type = "button";
  again.addEventListener("click", () => {
    offer.hidden = true;
    const form = $("#research-form");
    form.dataset.researchAgain = recent.company.toLowerCase();
    form.requestSubmit();
  });
  const actions = element("div", "job-actions");
  actions.append(open, again);
  offer.replaceChildren(
    element(
      "p",
      "",
      `You researched ${recent.company} ${timeAgo(recent.savedAt)}. Open that brief for free, or research again (one use).`,
    ),
    actions,
  );
  offer.hidden = false;
  open.focus();
}

$("#company").addEventListener("input", () => ($("#recent-brief").hidden = true));

$("#discover-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  if (stillRunning(outputs.discover, form)) return;
  const params = new URLSearchParams({
    industry: form.industry.value,
    location: form.location.value,
    size: form.size.value,
  });
  run(outputs.discover, form, `/api/discover?${params}`, "Finding companies", "Companies found", {
    companies: (answer) => {
      showCompanies(answer);
      rememberSearch("companies", answer);
    },
  });
});

// ----- Finding jobs -----

// Salary bands per currency, in whole yearly amounts: [lowest, highest or null].
const SALARY_BANDS = {
  default: [
    [0, 40000],
    [40000, 60000],
    [60000, 80000],
    [80000, 100000],
    [100000, 150000],
    [150000, null],
  ],
  GBP: [
    [0, 25000],
    [25000, 35000],
    [35000, 50000],
    [50000, 70000],
    [70000, 100000],
    [100000, null],
  ],
  EUR: [
    [0, 30000],
    [30000, 45000],
    [45000, 60000],
    [60000, 80000],
    [80000, 100000],
    [100000, null],
  ],
  INR: [
    [0, 300000],
    [300000, 600000],
    [600000, 1000000],
    [1000000, 2000000],
    [2000000, null],
  ],
  ZAR: [
    [0, 200000],
    [200000, 400000],
    [400000, 700000],
    [700000, null],
  ],
  BRL: [
    [0, 36000],
    [36000, 60000],
    [60000, 120000],
    [120000, 240000],
    [240000, null],
  ],
  MXN: [
    [0, 120000],
    [120000, 240000],
    [240000, 480000],
    [480000, null],
  ],
  PLN: [
    [0, 60000],
    [60000, 100000],
    [100000, 160000],
    [160000, null],
  ],
};
const CURRENCIES = {
  us: "USD",
  gb: "GBP",
  ca: "CAD",
  au: "AUD",
  nz: "NZD",
  in: "INR",
  sg: "SGD",
  za: "ZAR",
  de: "EUR",
  fr: "EUR",
  nl: "EUR",
  be: "EUR",
  at: "EUR",
  es: "EUR",
  it: "EUR",
  ch: "CHF",
  pl: "PLN",
  br: "BRL",
  mx: "MXN",
};

function money(amount, currency, compact = true, cents = false) {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency,
    minimumFractionDigits: 0,
    maximumFractionDigits: cents ? 2 : 0,
    notation: compact ? "compact" : "standard",
  }).format(amount);
}

function fillSalaryBands() {
  const currency = CURRENCIES[$("#job-country").value];
  const select = $("#job-salary");
  const any = element("option", "", "Any salary");
  any.value = "";
  select.replaceChildren(any);
  for (const [low, high] of SALARY_BANDS[currency] || SALARY_BANDS.default) {
    const text =
      high == null
        ? `${money(low, currency)} or more`
        : low === 0
          ? `Up to ${money(high, currency)}`
          : `${money(low, currency)}–${money(high, currency)}`;
    const option = element("option", "", text);
    option.value = `${low}-${high ?? ""}`;
    select.append(option);
  }
}
$("#job-country").addEventListener("change", fillSalaryBands);
fillSalaryBands();

$("#jobs-example").addEventListener("click", () => {
  $("#job-field").value = "Data analyst";
  $("#job-company").value = "";
  $("#job-website").value = "";
  $("#job-country").value = "us";
  fillSalaryBands();
  $("#job-level").value = "entry";
  $("#jobs-button").focus();
});

// A website comes only with "Jobs at …" on a company card; typing a company clears it.
$("#job-company").addEventListener("input", () => ($("#job-website").value = ""));

// Opens Find jobs for one company and searches its careers page.
function findJobsAt(company, website = "") {
  showTab("jobs");
  $("#job-field").value = "";
  $("#job-company").value = company;
  $("#job-website").value = website;
  $("#job-level").value = "";
  $("#job-salary").value = "";
  $("#jobs-form").requestSubmit();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

$("#jobs-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  if (!form.field.value.trim() && !form.company.value.trim()) {
    formError(form, "Please fill in “Field or job title”, or a company.", form.field);
    form.field.focus();
    return;
  }
  formError(form, "");
  const [salaryMin, salaryMax] = form.salary.value.split("-");
  const params = new URLSearchParams({
    field: form.field.value,
    company: form.company.value,
    website: form.website.value,
    country: form.country.value,
    salary_min: salaryMin || "",
    salary_max: salaryMax || "",
    level: form.level.value,
  });
  const output = outputs.jobs;
  output.setBusy(true);
  output.status.hidden = true;
  output.error.hidden = true;
  try {
    const answer = await requestJson(`/api/jobs?${params}`);
    showJobs(answer);
    rememberSearch("jobs", answer);
  } catch (error) {
    if (error.status === 400) formError(form, error.message);
    else output.showError(error.status ? error.message : OFFLINE);
  } finally {
    output.setBusy(false);
  }
});

// ----- Ask your briefs -----
// Answers come from the lines of the account's saved briefs only (ask/answer.py), so it
// needs sign-in.

function showAskSignIn() {
  const signedIn = Boolean(accessToken);
  $("#ask-sign-in").hidden = signedIn || !auth;
  $("#ask-button").disabled = !signedIn && Boolean(auth);
}

$("#ask-sign-in-button").addEventListener("click", () => openSignIn());

$("#ask-example").addEventListener("click", () => {
  $("#question").value = "Which companies raised money in 2026?";
  $("#ask-button").focus(); // only fills the box, like the other examples (2026-11-12)
});

$("#ask-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const question = form.question.value.trim();
  if (auth && !accessToken) {
    openSignIn();
    return;
  }
  if (question.length < 3) {
    formError(form, "Please type a question.", form.question);
    form.question.focus();
    return;
  }
  formError(form, "");
  const output = outputs.ask;
  output.setBusy(true);
  output.wait("Reading your briefs…");
  output.error.hidden = true;
  output.result.hidden = true;
  try {
    showAnswer(
      await requestJson("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      }),
    );
  } catch (error) {
    if (error.status === 400) formError(form, error.message);
    else output.showError(error.status ? error.message : OFFLINE);
  } finally {
    output.status.hidden = true;
    output.setBusy(false);
  }
});

function showAnswer({ question, sentences, sources, removed, searched }) {
  const result = outputs.ask.freshResult();
  result.append(element("h2", "", question));
  if (!sentences.length) {
    result.append(
      element("p", "answer-none", "Not found in your briefs."),
      element(
        "p",
        "muted",
        `Searched ${searched.briefs} saved ${searched.briefs === 1 ? "brief" : "briefs"}. No answer found. Research the company again, or ask another way.`,
      ),
    );
    outputs.ask.scrollToResult();
    return;
  }
  const answer = element("ul", "answer");
  for (const sentence of sentences) {
    const item = element("li");
    item.append(sentence.text, " ");
    for (const number of sentence.sources) {
      const source = sources.find((s) => s.number === number);
      const link = externalLink(source.url, `[${number}]`);
      link.className = "answer-cite";
      link.title = source.title;
      item.append(link);
    }
    if (sentence.unconfirmed)
      item.append(" ", element("span", "tag tone-caution partly-mark", "⚠ Partly confirmed"));
    answer.append(item);
  }
  result.append(answer);
  if (removed) {
    result.append(
      element(
        "p",
        "muted",
        `The fact check removed ${removed} ${removed === 1 ? "sentence" : "sentences"} its sources didn't state.`,
      ),
    );
  }
  result.append(element("h3", "", "Sources"));
  const list = element("ol", "answer-sources");
  for (const source of sources) {
    const item = element("li");
    item.value = source.number;
    // Like every link made from kept data, only an https address becomes one.
    const link = externalLink(source.url, source.title || source.url);
    const open = element("button", "link-button", `Open your ${source.company} brief`);
    open.type = "button";
    open.addEventListener("click", () => openAnswerBrief(source));
    item.append(link, element("span", "muted", ` · ${source.company} · `), open);
    // The brief lines this source backs: what the answer was written from.
    for (const line of source.lines)
      item.append(element("blockquote", "answer-quote", `Your brief: ${line}`));
    list.append(item);
  }
  result.append(list);
  outputs.ask.scrollToResult();
}

async function openAnswerBrief(source) {
  try {
    const brief = await accountBriefs.open({
      key: source.brief_id,
      savedAt: source.brief_saved_at,
    });
    showTab("research");
    showBrief(brief);
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (error) {
    outputs.ask.showError(error.message);
  }
}

const JOBS_AT_ONCE = 30;

// Adds jobs to the list 30 at a time, with a button for the rest.
function appendJobs(list, jobs) {
  const shown = jobs.slice(0, JOBS_AT_ONCE);
  for (const job of shown) list.append(jobCard(job));
  const rest = jobs.slice(JOBS_AT_ONCE);
  if (rest.length) {
    const item = element("li");
    const more = element(
      "button",
      "small",
      `Show ${Math.min(rest.length, JOBS_AT_ONCE)} more of ${rest.length}`,
    );
    more.type = "button";
    more.addEventListener("click", () => {
      item.remove();
      appendJobs(list, rest);
    });
    item.append(more);
    list.append(item);
  }
}

function showJobs({
  criteria,
  company,
  found_company: foundCompany,
  exists,
  careers_url: careersUrl,
  did_you_mean: didYouMean,
  source,
  source_url: sourceUrl,
  jobs,
  not_stated: unstated,
}) {
  const result = outputs.jobs.freshResult();
  if (company && !exists) {
    result.append(
      element("h2", "", `We couldn't find a company called “${company}”`),
      element(
        "p",
        "",
        didYouMean.length
          ? "Did you mean one of these?"
          : "Check the spelling, or leave the company blank to search remote jobs at many companies instead.",
      ),
    );
    if (didYouMean.length) {
      const actions = element("div", "job-actions");
      for (const name of didYouMean) {
        const button = element("button", "small", `Jobs at ${name} →`);
        button.type = "button";
        button.addEventListener("click", () => findJobsAt(name));
        actions.append(button);
      }
      result.append(actions);
    }
  } else if (company && !foundCompany) {
    result.append(
      element("h2", "", `${company} lists its jobs on its own site`),
      element(
        "p",
        "",
        "We couldn't read its job list here. Open it on its site, or search LinkedIn.",
      ),
    );
    const actions = element("div", "job-actions");
    if (careersUrl) {
      const site = externalLink(careersUrl, `${company} careers site ↗`);
      site.className = "button primary small";
      actions.append(site);
    }
    const linkedin = externalLink(
      `https://www.linkedin.com/jobs/search/?keywords=${encodeURIComponent(company)}`,
      "Jobs on LinkedIn ↗",
    );
    linkedin.className = "button small";
    actions.append(linkedin);
    result.append(actions);
  } else if (jobs.length + unstated.length === 0) {
    result.append(
      element("h2", "", "No jobs found"),
      element(
        "p",
        "",
        company
          ? `${company}'s careers page has no current jobs matching this. Try a broader field, or leave it blank to see all its jobs.`
          : "No current remote offers match this. Try a broader field (e.g. “analyst”), pick “Any salary”, or “Any level”.",
      ),
    );
  } else {
    result.append(
      element("h2", "", `${jobs.length + unstated.length} jobs: ${criteria}`),
      element("p", "muted", "Apply opens the job's own page."),
    );
    const list = element("ol", "companies jobs");
    appendJobs(list, jobs);
    if (unstated.length) {
      if (jobs.length)
        list.append(
          element("li", "group-heading", "These don't state the level or salary you picked"),
        );
      else
        list.append(
          element(
            "li",
            "group-heading",
            "None state the level or salary you picked, so here are the jobs that don't say",
          ),
        );
      appendJobs(list, unstated);
    }
    result.append(list);
  }
  if (source) {
    const credit = element("p", "muted small", "Jobs from ");
    credit.append(externalLink(sourceUrl, source));
    result.append(credit);
  }
  outputs.jobs.scrollToResult();
}

const PER_PERIOD = {
  year: "a year",
  month: "a month",
  week: "a week",
  day: "a day",
  hour: "an hour",
};

// "$54–$60.50 an hour". Cards saved before pay periods were kept are all yearly.
function salaryText({ salary_min: low, salary_max: high, currency, pay_period: period = "year" }) {
  if ((low == null && high == null) || !currency) return null;
  const per = PER_PERIOD[period] || PER_PERIOD.year;
  const amount = (value) => money(value, currency, false, period === "hour");
  try {
    if (low == null || high == null || low === high) return `${amount(low ?? high)} ${per}`;
    return `${amount(low)}–${amount(high)} ${per}`;
  } catch {
    return null; // a currency code the browser doesn't know
  }
}

function postedText(iso) {
  const days = Math.floor((Date.now() - new Date(iso)) / 86400000);
  if (Number.isNaN(days)) return null;
  // Some listings are years old and still open: "1177 days ago" made them look abandoned.
  if (days > 365) return "Over a year ago";
  return days <= 0 ? "Today" : days === 1 ? "Yesterday" : `${days} days ago`;
}

function jobCard(job) {
  const card = element("li", "company job");
  const heading = element("div", "company-heading");
  heading.append(element("h3", "", job.title));
  card.append(heading);
  card.append(
    element("p", "job-employer", [job.company, job.location].filter(Boolean).join(" · ")),
  );

  const facts = element("dl", "facts");
  const add = (term, value) =>
    facts.append(element("dt", "", term), element("dd", "", value || "Not stated"));
  add("Salary", salaryText(job));
  add("Level", job.level);
  add("Posted", postedText(job.posted));
  if (job.contract) add("Type", job.contract);
  if (job.category) add("Category", job.category);
  card.append(facts);
  if (job.description) card.append(element("p", "job-description", job.description));

  const actions = element("div", "job-actions");
  const apply = externalLink(job.apply_url, "Apply ↗");
  apply.className = "button primary small";
  actions.append(apply);
  if (job.linkedin_url) {
    const linkedin = externalLink(job.linkedin_url, "Company on LinkedIn ↗");
    linkedin.className = "button small";
    actions.append(linkedin);
  }
  if (job.company) {
    const research = element("button", "small", `Research ${job.company} →`);
    research.type = "button";
    research.addEventListener("click", () => researchCompany(job.company));
    actions.append(research);
  }
  if (job.apply_url) {
    actions.append(
      savedJobs.button({
        title: job.title,
        company: job.company || "",
        location: job.location || "",
        url: job.apply_url,
        card: job,
      }),
    );
  }
  card.append(actions);
  return card;
}

// Opens Research with a company filled in, spending nothing. Without a confirmed website,
// one is looked up first. False if a brief is already running, so the boxes stay as they are.
function fillResearch(name, website = "") {
  showTab("research");
  if (stillRunning(outputs.research, $("#research-form"))) return false;
  $("#company").value = name;
  $("#website").value = website;
  websiteFor = website ? name : null; // the card's confirmed website belongs to this name
  keptName = null;
  if (website) setLookup("");
  else lookUpWebsite(" Then press Research.");
  window.scrollTo({ top: 0, behavior: "smooth" });
  return true;
}

// Research a company from a card or a saved list: with a confirmed website the brief
// starts at once; without one, its website is looked up first and Research waits.
function researchCompany(name, website = "") {
  if (fillResearch(name, website) && website) $("#research-form").requestSubmit();
}

// ----- Saved lists: Saved jobs and Saved companies -----
// "Save job" on a job card and "Save" on a company card keep that exact card (on
// 2026-10-31). The Saved page (/saved) draws each one again, as it was; pressing
// "Saved ✓" on any card, there or in results, removes it. Signed in, they're kept with the
// account (accounts/saved_items.py), on any device; guests' stay in this browser.

const MAX_SAVED_ITEMS = 100; // jobs or companies each, as the server keeps (MAX_SAVED)

function savedList({
  slug,
  noun,
  storageKey,
  apiPath,
  sameAs,
  saveLabel,
  empty,
  drawCards,
  sideEntry,
  onShow = () => {},
}) {
  let items = []; // the latest list, newest first, each with a `key`
  let request = 0;
  const id = (part) => $(`#saved-${slug}-${part}`);
  const side = (part) => $(`#side-saved-${slug}-${part}`);
  const unreachable = `Couldn't reach your saved ${noun}. Please try again.`;

  const stored = () => {
    try {
      return JSON.parse(localStorage.getItem(storageKey)) || [];
    } catch {
      return []; // storage blocked (private window) or unreadable: nothing saved
    }
  };
  const store = (list) => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(list.slice(0, MAX_SAVED_ITEMS)));
    } catch {
      throw new Error(
        `This browser won't keep saved ${noun} (storage is blocked). Sign in to keep them with your account.`,
      );
    }
  };
  const inAccount = {
    where: "Saved to your account, on any device.",
    list: async () =>
      (await requestJson(apiPath, {}, unreachable)).items.map((item) => ({
        ...item,
        key: item.id,
      })),
    save: (item) =>
      requestJson(
        apiPath,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(item),
        },
        unreachable,
      ),
    remove: (item) => requestJson(`${apiPath}/${item.key}`, { method: "DELETE" }, unreachable),
  };
  const inBrowser = {
    where: "Saved in this browser only. Sign in to keep them on any device.",
    list: async () => stored().map((item) => ({ ...item, key: sameAs(item) })),
    save: async (item) =>
      store([
        { ...item, saved_at: new Date().toISOString() },
        ...stored().filter((saved) => sameAs(saved) !== sameAs(item)),
      ]),
    remove: async (item) => store(stored().filter((saved) => sameAs(saved) !== item.key)),
  };
  const place = () => (accessToken ? inAccount : inBrowser);

  function showButton(button) {
    const saved = items.some((item) => sameAs(item) === button.dataset.saved);
    button.textContent = saved ? "Saved ✓" : saveLabel;
    button.setAttribute("aria-pressed", String(saved));
  }

  // The button a card shows: saves `item`, or removes it once saved.
  function button(item) {
    const save = element("button", `small save-${slug}`);
    save.type = "button";
    save.dataset.saved = sameAs(item);
    showButton(save);
    save.addEventListener("click", async () => {
      const saved = items.find((old) => sameAs(old) === sameAs(item));
      const problem = save.parentElement.nextElementSibling;
      if (problem?.classList.contains("save-error")) problem.remove();
      save.disabled = true;
      try {
        if (saved) await place().remove(saved);
        else await place().save(item);
      } catch (error) {
        save.disabled = false;
        const message = element("p", "form-error save-error", error.message);
        message.setAttribute("role", "alert");
        save.parentElement.after(message);
        return;
      }
      await show();
      save.disabled = false;
    });
    return save;
  }

  function showEmpty(text, withAction) {
    const box = id("empty");
    box.replaceChildren(text);
    if (withAction) {
      const go = element("button", "small", empty.action);
      go.type = "button";
      go.addEventListener("click", () => showTab(empty.tab));
      box.append(" ", go);
    }
    box.hidden = false;
  }

  function drawSidePanel() {
    side("where").hidden = items.length === 0;
    side("empty").textContent = empty.side;
    side("empty").hidden = items.length > 0;
    side("list").replaceChildren(
      ...items.map((item) => {
        const row = element("li");
        row.append(sideEntry(item));
        return row;
      }),
    );
  }

  // The Saved page's cards, and every result card's button, from the latest saved items.
  async function show() {
    const where = place();
    const asked = ++request;
    id("where").textContent = where.where;
    side("where").textContent = where.where;
    let latest;
    try {
      latest = await where.list();
    } catch (error) {
      if (asked === request) {
        showEmpty(error.message, false);
        side("empty").textContent = error.message;
        side("empty").hidden = false;
      }
      return;
    }
    if (asked !== request) return; // signed in or out meanwhile: a newer list is coming
    items = latest;
    id("empty").hidden = items.length > 0;
    if (!items.length) showEmpty(empty.text, true);
    id("list").replaceChildren(...drawCards(items));
    drawSidePanel();
    document.querySelectorAll(`.save-${slug}`).forEach(showButton);
    onShow(items);
  }

  return { button, show, items: () => items };
}

const savedJobs = savedList({
  slug: "jobs",
  noun: "jobs",
  storageKey: "firmfinds.savedJobs",
  apiPath: "/api/saved-jobs",
  sameAs: (job) => job.url,
  saveLabel: "Save job",
  empty: {
    text: "No saved jobs yet. Press Save job in Find jobs to keep one here.",
    action: "Go to Find jobs",
    tab: "jobs",
    side: "Jobs you save appear here.",
  },
  sideEntry: (item) => sideLink(item.url, item.title, item.company),
  // Jobs saved before cards were kept are drawn from what was saved then.
  drawCards: (items) =>
    items.map((item) =>
      jobCard(
        hasCard(item)
          ? item.card
          : {
              title: item.title,
              company: item.company,
              location: item.location,
              apply_url: item.url,
            },
      ),
    ),
});

const savedCompanies = savedList({
  slug: "companies",
  noun: "companies",
  storageKey: "firmfinds.savedCompanies",
  apiPath: "/api/saved-companies",
  // The same name and website is the same company (as the server keeps them).
  sameAs: (company) => `${company.name}\n${company.website}`,
  saveLabel: "Save",
  empty: {
    text: "No saved companies yet. Press Save in Find companies to keep one here.",
    action: "Go to Find companies",
    tab: "discover",
    side: "Companies you save appear here.",
  },
  sideEntry: sideCompany,
  drawCards: (items) => {
    const numberFor = sourceNumbers();
    return items.map((item) =>
      companyCard(hasCard(item) ? item.card : companyFromFields(item), numberFor, item.search),
    );
  },
  onShow: (items) => {
    $("#saved-companies-download").hidden = items.length === 0;
  },
});

// A saved job in the side bar: opens the listing in a new tab.
function sideLink(url, title, detail) {
  const link = externalLink(url, title);
  link.classList.add("link-button");
  if (detail) link.append(element("span", "when", detail));
  return link;
}

for (const link of document.querySelectorAll(".side-see-all")) {
  link.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    savedTab = link.dataset.savedTab;
    goTo("/saved");
  });
}

// A saved company in the side bar: opens Research filled in, and Research spends the use
// only when pressed (2026-11-09: researching it "is the point of saving").
function sideCompany(item) {
  const open = element("button", "link-button", item.name);
  open.type = "button";
  if (item.location) open.append(element("span", "when", item.location));
  open.addEventListener("click", () => {
    if (fillResearch(item.name, item.research_website || ""))
      $("#research-button").focus({ preventScroll: true });
  });
  return open;
}

function hasCard(item) {
  return item.card && Object.keys(item.card).length > 0;
}

// A company saved before cards were kept, as a card: its saved text, no sources.
function companyFromFields(item) {
  const status = item.research_website ? "confirmed" : "missing";
  return {
    name: item.name,
    website: item.website,
    research_website: item.research_website,
    does: item.does,
    location: item.location,
    employees: item.employees,
    named_in: [],
    site_status: status,
    site_label: status === "confirmed" ? "site checked" : "website not found",
  };
}

$("#saved-companies-download").addEventListener("click", () =>
  downloadCompaniesCsv(savedCompanies.items()),
);

$("#menu-saved-button").addEventListener("click", (event) => {
  event.preventDefault();
  if (briefsDrawer.open) briefsDrawer.close();
  if (onSavedPage) window.scrollTo({ top: 0 });
  else goTo("/saved");
});

// A spreadsheet of the saved companies, made in the browser (no request, works for guests).
function downloadCompaniesCsv(companies) {
  const header = [
    "Name",
    "Website",
    "What it does",
    "Based in",
    "Employees",
    "Found by searching",
    "Saved on",
  ];
  const rows = companies.map((company) => [
    company.name,
    company.website,
    company.does,
    company.location,
    company.employees,
    company.search,
    company.saved_at ? company.saved_at.slice(0, 10) : "",
  ]);
  // A byte-order mark so Excel reads "≈" and accents as UTF-8.
  const text = `﻿${[header, ...rows].map((cells) => cells.map(csvCell).join(",")).join("\r\n")}\r\n`;
  const link = element("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  link.download = "FirmFinds_saved_companies.csv";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

// One quoted spreadsheet cell. Text a spreadsheet would run as a formula (=, +, -, @) gets
// a leading ' so it stays text: company descriptions come from web pages.
function csvCell(value) {
  let text = String(value ?? "");
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return `"${text.replaceAll('"', '""')}"`;
}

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

function setLookup(
  text,
  tone = "",
  choices = [],
  onChoose = (match) => useWebsite(match, choices),
) {
  const box = $("#website-lookup");
  box.replaceChildren();
  box.className = `lookup ${tone}`;
  if (text) box.append(element("span", "", text));
  for (const match of choices) {
    const button = element("button", "choice", `${match.company} · ${match.website}`);
    button.type = "button";
    button.addEventListener("click", () => onChoose(match));
    box.append(button);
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
  const others =
    matches.length > 1
      ? " Pick another below if that's the wrong company."
      : " Change it if that's the wrong company.";
  // One message for every site, including those that refuse our visit (2026-11-04).
  setLookup(`✓ Found ${match.website}.${others}${next}`, "ok", matches.length > 1 ? matches : []);
}

let lookupInFlight = null; // { name, next, done }: the lookup being answered

// Looks up the website for the typed name. `next` is added to the message when a site
// is filled in (e.g. what to do now). Returns once the field is filled or a choice shown.
// Pressing Enter in the name box fires "change" and then submits, so both ask at once; one
// lookup answers both (each can cost an AI call and use up a lookup; sweep, 2026-11-06).
function lookUpWebsite(next = "") {
  const name = $("#company").value.trim();
  if (!name || $("#website").value.trim() || name === keptName) return Promise.resolve();
  if (lookupInFlight?.name === name) {
    lookupInFlight.next ||= next;
    return lookupInFlight.done;
  }
  const lookup = { name, next };
  lookupInFlight = lookup;
  lookup.done = findWebsite(lookup).finally(() => {
    if (lookupInFlight === lookup) lookupInFlight = null;
  });
  return lookup.done;
}

async function findWebsite(lookup) {
  const { name } = lookup;
  const request = ++lookupRequest;
  setLookup("Finding the website…", "busy");
  let matches = [];
  let suggestions = [];
  try {
    // Signed in, a lookup counts in the account's own limits, not the guests'.
    const body = await requestJson(`/api/website?${new URLSearchParams({ company: name })}`);
    matches = body.matches || [];
    suggestions = body.did_you_mean || [];
  } catch (error) {
    if (request === lookupRequest) setLookup(error.status ? error.message : OFFLINE, "warn");
    return;
  }
  if (request !== lookupRequest || $("#company").value.trim() !== name) return; // outdated
  if (matches.length === 0 && suggestions.length > 0) {
    suggestSpelling(name, suggestions);
  } else if (matches.length === 0) {
    setLookup(`Couldn't find a website for “${name}”. Please enter it.`, "warn");
    $("#website").focus();
  } else if (matches.length === 1) {
    useWebsite(matches[0], matches, lookup.next);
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
  $("#company").value = "Nvidia";
  $("#website").value = "";
  lookUpWebsite();
  $("#research-button").focus();
});

// Clear empties a tool's boxes for the next search; the result below stays until the next
// search or another brief (2026-11-12). It's off while that tool's run is working.
function clearForm(name) {
  if (outputs[name].running) return;
  const form = panels[name].querySelector("form");
  form.reset();
  formError(form, "");
  if (name === "research") {
    websiteFor = null;
    keptName = null;
    lookupRequest++; // a website lookup still on its way is dropped
    setLookup("");
    $("#recent-brief").hidden = true;
  }
  if (name === "prep") resetPrep(); // prep.js
  if (name === "jobs") {
    $("#job-website").value = ""; // reset() keeps a hidden box's value
    fillSalaryBands();
  }
  form.querySelector("input:not([type=hidden])").focus();
}
for (const name of toolOrder) {
  panels[name].querySelector("[data-clear]").addEventListener("click", () => clearForm(name));
}

$("#discover-example").addEventListener("click", () => {
  $("#industry").value = "B2B SaaS";
  $("#location").value = "Urbana-Champaign, Illinois";
  $("#size").value = "51-200";
  $("#discover-button").focus();
});

// ----- Results -----

// ----- Settings -----
// Display (theme, text size, font, spacing) for everyone; account actions when signed
// in (2026-10-30). Changes apply at once and are kept in this
// browser; signed in, also with the account (accounts/settings.py), so devices match.
// display-settings.js applies the browser's copy before the page is first drawn.

const SETTING_CHOICES = [
  [
    "theme",
    "Theme",
    [
      ["system", "Match my device"],
      ["light", "Light"],
      ["dark", "Dark"],
    ],
  ],
  [
    "text_size",
    "Text size",
    [
      ["normal", "Normal"],
      ["larger", "Larger"],
      ["largest", "Largest"],
    ],
  ],
  [
    "font",
    "Font",
    [
      ["atkinson", "Atkinson Hyperlegible Next"],
      ["noto", "Noto Sans"],
      ["lato", "Lato"],
    ],
  ],
  [
    "spacing",
    "Spacing",
    [
      ["comfortable", "Comfortable"],
      ["compact", "Compact"],
    ],
  ],
];
const FONT_PREVIEW = { atkinson: "Atkinson Hyperlegible Next", noto: "Noto Sans", lato: "Lato" };
let readerSettings = storedSettings();
let settingsSaveTimer = null;

function storedSettings() {
  try {
    return JSON.parse(localStorage.getItem("firmfinds-settings") || "{}");
  } catch {
    return {};
  }
}

function keepSettings() {
  try {
    localStorage.setItem("firmfinds-settings", JSON.stringify(readerSettings));
  } catch {
    // Private windows: the settings last until the page closes.
  }
}

function settingsStatus(text) {
  $("#settings-status").textContent = text;
}

function changeSetting(name, value) {
  readerSettings = { ...readerSettings, [name]: value };
  applyDisplaySettings(readerSettings);
  keepSettings();
  settingsStatus(""); // no "Saved" message: the page changing says it; errors do show
  if (!accessToken) return;
  clearTimeout(settingsSaveTimer);
  settingsSaveTimer = setTimeout(saveSettingsToAccount, 300);
}

async function saveSettingsToAccount() {
  try {
    readerSettings = await requestJson(
      "/api/account/settings",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(readerSettings),
      },
      "Couldn't save your settings.",
    );
    keepSettings();
  } catch (error) {
    settingsStatus(`${error.message} They still apply in this browser.`);
  }
}

// After signing in: the account's settings win, so every device looks the same.
async function loadAccountSettings() {
  if (!accessToken) return;
  try {
    readerSettings = await requestJson("/api/account/settings");
    applyDisplaySettings(readerSettings);
    keepSettings();
    if (onSettingsPage) showSettings();
  } catch {
    // Offline or busy: this browser's copy stays in use.
  }
}

function showSettings() {
  const groups = SETTING_CHOICES.map(([name, title, options]) => {
    const group = element("fieldset", "settings-group");
    group.append(element("legend", "", title));
    const chosen = readerSettings[name] || options[0][0];
    for (const [value, text] of options) {
      const label = choice(`setting-${name}`, value, text);
      const input = label.querySelector("input");
      input.checked = value === chosen;
      input.addEventListener("change", () => changeSetting(name, value));
      if (name === "font")
        label.lastChild.style.fontFamily = `"${FONT_PREVIEW[value]}", system-ui, sans-serif`;
      group.append(label);
    }
    return group;
  });
  $("#settings-display").replaceChildren(...groups);
  showSettingsAccount();
}

// What Settings offers depends on being signed in, which can change while it's open.
function showSettingsAccount() {
  const signedIn = Boolean(accessToken);
  $("#settings-account").hidden = !signedIn;
  $("#settings-guest-note").hidden = signedIn;
}

$("#menu-settings-button").addEventListener("click", (event) => {
  event.preventDefault();
  if (briefsDrawer.open) briefsDrawer.close();
  if (onSettingsPage) window.scrollTo({ top: 0 });
  else goTo("/settings");
});

// A confirm screen before deleting (2026-10-30). `action` runs on Confirm and may
// throw: its message shows on the screen, which stays open to try again or cancel. With
// `phrase`, Confirm works only once it's typed. `danger: false` is for a question that
// deletes nothing.
function confirmScreen({ title, message, confirmLabel, phrase = "", danger = true, action }) {
  const dialog = $("#confirm-dialog");
  $("#confirm-title").textContent = title;
  $("#confirm-message").textContent = message;
  $("#confirm-ok").textContent = confirmLabel;
  $("#confirm-ok").className = danger ? "danger" : "primary";
  $("#confirm-typed").hidden = !phrase;
  $("#confirm-phrase").textContent = phrase;
  $("#confirm-input").value = "";
  $("#confirm-error").hidden = true;
  $("#confirm-ok").disabled = false;
  $("#confirm-form").onsubmit = async (event) => {
    event.preventDefault();
    if (phrase && $("#confirm-input").value.trim().toLowerCase() !== phrase) {
      $("#confirm-error").textContent = `Please type "${phrase}" to confirm.`;
      $("#confirm-error").hidden = false;
      return;
    }
    $("#confirm-ok").disabled = true;
    try {
      await action($("#confirm-input").value);
      dialog.close();
    } catch (problem) {
      $("#confirm-error").textContent = problem.message;
      $("#confirm-error").hidden = false;
      $("#confirm-ok").disabled = false;
    }
  };
  dialog.showModal();
  (phrase ? $("#confirm-input") : $("#confirm-cancel")).focus();
}
$("#confirm-cancel").addEventListener("click", () => $("#confirm-dialog").close());

function confirmDeleteAllBriefs() {
  confirmScreen({
    title: "Delete all your briefs?",
    message: accessToken
      ? "Every brief saved to your account will be deleted, on all your devices. This can't be undone."
      : "Every brief saved in this browser will be deleted. This can't be undone.",
    confirmLabel: "Delete all briefs",
    action: async () => {
      try {
        await pastBriefs().removeAll();
      } finally {
        showSavedBriefs();
      }
    },
  });
}

$("#settings-delete-briefs").addEventListener("click", confirmDeleteAllBriefs);

$("#settings-delete-account").addEventListener("click", () => {
  confirmScreen({
    title: "Delete your account?",
    message: "This deletes your account and everything kept with it. It can't be undone.",
    confirmLabel: "Delete my account",
    phrase: "delete my account",
    action: async (typed) => {
      await requestJson(
        "/api/account/delete",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ confirm: typed }),
        },
        "Couldn't delete your account. Please try again.",
      );
      await auth?.auth.signOut();
      settingsStatus("Your account and everything kept about it were deleted.");
    },
  });
});

// "Report a problem" (2026-10-30): one short form, since readers who already trust a
// system report problems less. The line, a reason, an optional note; never who sent it.
const REPORT_REASONS = {
  wrong: "The fact is wrong",
  outdated: "It's outdated",
  other_company: "It's about another company",
  source: "The source doesn't say this",
  other: "Something else",
};

function choice(name, value, text) {
  const label = element("label", "report-choice");
  const input = element("input");
  input.type = "radio";
  input.name = name;
  input.value = value;
  label.append(input, element("span", "", text));
  return label;
}

function openReport(company, brief) {
  const lines = [...brief.querySelectorAll("li")]
    .filter((item) => !item.closest("ol.sources") && !item.classList.contains("change-removed"))
    .map((item) => item.textContent.replace(/\s+/g, " ").trim())
    .filter(Boolean);
  const dialog = element("dialog", "report-dialog");
  dialog.setAttribute("aria-labelledby", "report-title");
  const form = element("form");
  const top = element("div", "dialog-close-row");
  const title = element("h2", "", "Report a problem");
  title.id = "report-title";
  const cancel = element("button", "link-button", "Close");
  cancel.type = "button";
  cancel.addEventListener("click", () => dialog.close());
  top.append(title, cancel);
  const which = element("fieldset", "report-lines");
  which.append(
    element("legend", "", "Which line?"),
    ...lines.map((line) => choice("line", line, line)),
  );
  const why = element("fieldset");
  why.append(
    element("legend", "", "What's wrong?"),
    ...Object.entries(REPORT_REASONS).map(([value, text]) => choice("reason", value, text)),
  );
  const noteLabel = element("label", "report-note-label", "Anything else? ");
  noteLabel.append(element("span", "optional", "(optional)"));
  const note = element("textarea");
  note.name = "note";
  note.maxLength = 500;
  note.rows = 3;
  noteLabel.htmlFor = note.id = "report-note";
  const error = element("p", "form-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  const send = element("button", "primary", "Send report");
  send.type = "submit";
  const privacy = element(
    "p",
    "hint",
    `About the brief on ${company}. We don't record who sent it.`,
  );
  form.append(top, which, why, noteLabel, note, error, send, privacy);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const line = form.querySelector("input[name=line]:checked")?.value;
    const reason = form.querySelector("input[name=reason]:checked")?.value;
    error.hidden = Boolean(line && reason);
    if (!line || !reason) {
      error.textContent = line
        ? "Please choose what's wrong."
        : "Please choose the line that has the problem.";
      return;
    }
    send.disabled = true;
    send.textContent = "Sending…";
    try {
      const response = await fetch("/api/report", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ company, line, reason, note: note.value }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(body.error || "Couldn't send your report. Please try again.");
      const thanks = element(
        "p",
        "report-thanks",
        "Thanks. Your report helps us check this brief.",
      );
      thanks.setAttribute("role", "status");
      const done = element("button", "primary", "Close");
      done.type = "button";
      done.addEventListener("click", () => dialog.close());
      form.replaceChildren(top, thanks, done);
      done.focus();
    } catch (problem) {
      error.textContent = problem.message;
      error.hidden = false;
      send.disabled = false;
      send.textContent = "Send report";
    }
  });
  dialog.append(form);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

// When a backup AI model wrote part of the brief, say so at its top, not only in the
// Reliability notes at its end (2026-10-30). A warning with an icon, a signal word,
// and a warning color is noticed far more (Ebert et al. 2022: about 65% more protective
// action); it shows only when it happened, which is rare, so people don't learn to skip it.
const BACKUP_NOTE = "The main AI model was down";

function showBackupNote(brief) {
  const line = [...brief.querySelectorAll("li")].find((item) =>
    item.textContent.startsWith(BACKUP_NOTE),
  );
  if (!line) return;
  const note = element("p", "backup-note");
  note.setAttribute("role", "note");
  const message = element("span");
  message.append(
    element("strong", "", "Note: "),
    `${line.textContent.trim()} Check its facts against the linked sources with extra care.`,
  );
  const icon = element("span", "backup-icon", "⚠");
  icon.setAttribute("aria-hidden", "true"); // "Note:" says it in words
  note.append(icon, message);
  const firstSection = brief.querySelector(":scope > h2");
  brief.insertBefore(note, firstSection);
}

// The brief as readable text for an email or a doc: no "**" or "##" (2026-10-30).
// Headings stay on lines of their own, bullets become "•", citations [1] and the source
// list stay, so every fact can still be checked.
function briefAsText(markdown) {
  return markdown
    .split("\n")
    .map((line) =>
      line
        .replace(/^#{1,6}\s+/, "")
        .replace(/^(\s*)[-*]\s+/, "$1• ")
        .replace(/\*\*([^*]+)\*\*/g, "$1")
        .replace(/(^|\s)_([^_]+)_(?=\s|$|[.,;:])/g, "$1$2")
        .replace(/\s+$/, ""),
    )
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

// Prints only the brief (style.css, "@media print"); browsers name the PDF after the page
// title, so it is "FirmFinds_<Company>" while printing ("FirmFinds_Notion.pdf").
// `tab` is the tab whose result is printed: a brief's, or a prep pack's ("prep").
function printBrief(company, tab = "research") {
  const title = document.title;
  document.title = `FirmFinds_${company.replace(/[^\p{L}\p{N}]+/gu, "_").replace(/^_|_$/g, "")}`;
  document.body.classList.add("printing-brief");
  document.body.dataset.printing = tab;
  window.addEventListener(
    "afterprint",
    () => {
      document.title = title;
      document.body.classList.remove("printing-brief");
      delete document.body.dataset.printing;
    },
    { once: true },
  );
  window.print();
}

// The two buttons every brief and prep pack has: its PDF (the browser's own "Save as PDF";
// 2026-10-30) and its text for an email or a doc.
function downloadButton(name, tab) {
  const download = element("button", "primary", "Download PDF");
  download.type = "button";
  download.addEventListener("click", () => printBrief(name, tab));
  return download;
}

function copyTextButton(markdown) {
  const copy = element("button", "", "Copy text");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(briefAsText(markdown));
      copy.textContent = "Copied ✓";
      setTimeout(() => (copy.textContent = "Copy text"), 2000);
    } catch {
      // e.g. a browser that blocks clipboard access: stays until it's tried again
      copy.textContent = "Couldn't copy: select the text instead";
    }
  });
  return copy;
}

// What a brief's HTML may hold: the tags, attributes, and classes the server writes
// (SAFE_TAGS and SAFE_CLASSES in web/app.py; keep the two alike). The server already sends
// only these, but a saved brief keeps the HTML made the day it was saved, in the account or
// in this browser, so a later fix on the server never reached it (security cycle,
// 2026-11-15). Every brief is cleaned here too, just before it is shown.
const BRIEF_TAGS = {
  A: ["href", "target", "rel", "class", "title", "data-source", "data-quote"],
  BUTTON: ["type", "class", "data-copy", "data-tip"],
  SPAN: ["class", "tabindex", "data-tip"],
  STRONG: ["class", "tabindex", "data-tip"],
  LI: ["id"],
  OL: ["class"],
};
for (const tag of "BLOCKQUOTE BR CODE EM H1 H2 H3 H4 H5 H6 HR P PRE UL".split(" "))
  BRIEF_TAGS[tag] = [];
const BRIEF_CLASSES = new Set(
  (
    "citation copy partly-mark phone-extension source-details source-number sources tag " +
    "tone-confirmed tone-info tone-neutral tone-problem tone-caution tone-ai"
  ).split(" "),
);
const BRIEF_VALUES = {
  href: (value) => /^https:\/\//.test(value),
  target: (value) => value === "_blank",
  rel: (value) => value === "noopener noreferrer",
  class: (value) => value.split(/\s+/).every((name) => BRIEF_CLASSES.has(name)),
  id: (value) => /^src-\d+$/.test(value),
  type: (value) => value === "button",
  tabindex: (value) => value === "0",
  "data-source": (value) => /^\d+$/.test(value),
};

// The brief's HTML as page content holding only what a brief is made of. It is read into a
// template, where nothing loads or runs, and everything else is taken out there.
function cleanBrief(html) {
  const template = document.createElement("template");
  template.innerHTML = html;
  for (const node of [...template.content.querySelectorAll("*")]) {
    const allowed = Object.hasOwn(BRIEF_TAGS, node.tagName) ? BRIEF_TAGS[node.tagName] : null;
    if (!allowed) {
      node.remove(); // with all inside it: a brief never has such a tag
      continue;
    }
    for (const name of node.getAttributeNames()) {
      const fits = BRIEF_VALUES[name];
      if (allowed.includes(name) && (!fits || fits(node.getAttribute(name)))) continue;
      if (name === "href" && allowed.includes(name)) node.setAttribute("href", "#");
      else node.removeAttribute(name);
    }
  }
  return template.content;
}

// `savedAt` is set when a past brief is reopened from this browser: it isn't saved again.
function showBrief({
  company,
  html,
  markdown,
  sources,
  changes = null,
  update = null,
  savedAt = null,
}) {
  briefSources = sources;
  briefCompany = company;
  const result = outputs.research.freshResult();
  if (savedAt) {
    outputs.research.status.hidden = true;
    outputs.research.error.hidden = true;
    result.append(
      element(
        "p",
        "notice",
        `Saved brief from ${savedDate(savedAt)}. Research ${company} again for the latest.`,
      ),
    );
  } else if (accessToken) {
    showSavedBriefs(); // the server saved it to the account before sending it
  } else {
    saveBrief({ company, html, markdown, sources });
  }
  const nothingNew = changes && !changes.sections.some((section) => section.lines.length);
  if (update && !savedAt) result.append(updateNotice(company, update, nothingNew));
  const toolbar = document.createElement("div");
  toolbar.className = "toolbar";
  const brief = document.createElement("div");
  brief.className = "brief";
  brief.append(cleanBrief(html));
  showBackupNote(brief);
  const report = document.createElement("button");
  report.type = "button";
  report.textContent = "Report a problem";
  report.addEventListener("click", () => openReport(company, brief));
  toolbar.append(downloadButton(company), copyTextButton(markdown), report);
  result.append(toolbar);
  // An update's note already says when nothing is new.
  if (changes && !(update && nothingNew && !savedAt))
    result.append(markChanges(brief, changes, result));
  result.append(brief);
  briefOutlineSections = [...brief.querySelectorAll(":scope > h2")];
  showOutline();
  outputs.research.scrollToResult();
}

// What changed since the last brief on this company, marked like a git diff right in the
// sections that changed: new lines tinted green with +, the lines they replaced (or
// leaders no longer listed) inserted in red with −. A checkbox above the brief turns the
// marks on and off (2026-10-28). The server decides what changed
// (research/changes.py), never the AI. Returns the bar to show above the brief.
function markChanges(brief, { since, sections }, result) {
  const bar = element("div", "changes-bar");
  const count = sections.reduce((total, section) => total + section.lines.length, 0);
  if (!count) {
    bar.append(
      element(
        "p",
        "muted",
        `No changes since ${savedDate(since)}: nothing new since your last brief on this company.`,
      ),
    );
    return bar;
  }
  for (const section of sections) markSection(brief, section);
  const toggle = element("input");
  toggle.type = "checkbox";
  toggle.checked = true;
  toggle.id = "show-changes";
  const label = element("label", "", ` Show changes since ${savedDate(since)} (${count})`);
  label.htmlFor = toggle.id;
  label.prepend(toggle);
  toggle.addEventListener("change", () =>
    result.classList.toggle("changes-hidden", !toggle.checked),
  );
  result.classList.remove("changes-hidden");
  const legend = element("span", "changes-legend");
  legend.append(
    element("span", "change-added", "+ new"),
    " ",
    element("span", "change-removed", "− before"),
  );
  bar.append(legend, label); // the key left, the checkbox right
  return bar;
}

const plainText = (text) =>
  text
    .toLowerCase()
    .replace(/\[\d+\]/g, "")
    .replace(/\s+/g, " ")
    .trim();

// Marks one section's changes in place. A changed line's old version goes right above
// its new one; anything not found in the brief is added at the end of the section.
function markSection(brief, { title, lines }) {
  const heading = [...brief.querySelectorAll(":scope > h2")].find(
    (h) => h.textContent.trim() === title,
  );
  if (!heading) return;
  let list = heading.nextElementSibling;
  while (list && list.tagName !== "UL" && list.tagName !== "OL" && list.tagName !== "H2")
    list = list.nextElementSibling;
  if (!list || list.tagName === "H2") {
    list = element("ul");
    heading.after(list);
  }
  let waiting = []; // old versions to place above the next new line
  for (const line of lines) {
    if (line.kind === "removed") {
      waiting.push(changeItem("removed", line.text));
      continue;
    }
    const key = plainText(line.text).slice(0, 60);
    let item = [...list.children].find((li) => plainText(li.textContent).includes(key));
    if (!item) {
      item = element("li", "", line.text);
      list.append(item);
    }
    markItem(item, "added");
    for (const old of waiting) item.before(old);
    waiting = [];
  }
  for (const old of waiting) list.append(old); // no longer listed
}

function changeItem(kind, text) {
  const item = element("li", "", text);
  markItem(item, kind);
  return item;
}

function markItem(item, kind) {
  item.classList.add(`change-${kind}`);
  const sign = element("span", "change-sign", kind === "added" ? "+" : "−");
  sign.setAttribute("aria-hidden", "true");
  // Screen readers hear a word, since they can't see the color or the sign.
  item.prepend(
    sign,
    element("span", "visually-hidden change-word", kind === "added" ? "New: " : "Before: "),
  );
}

// ----- Side panels: the brief's sections (left) and past briefs (right) -----
// (2026-10-28): on wide screens the brief's section headings
// sit on the left and past briefs on the right: a signed-in account's (any device), or
// this browser's for guests.

// Which side panels each address has; every other page has none (2026-11-09). Past
// briefs stay in the menu on narrow screens.
// About and Privacy and Terms have the left one only, as their table of contents (on
// 2026-11-15).
const SIDE_PANELS_AT = {
  "/": "briefs",
  "/companies": "companies",
  "/jobs": "jobs",
  "/new": "prep",
  "/about": "contents",
  "/legal": "contents",
};
const SAVED_KEY = "firmfinds.savedBriefs";
const MAX_SAVED = 12;
let briefOutlineSections = [];
let packOutlineSections = []; // the open prep pack's headings (prep.js)

// Scrolls to one of the brief's sections (from the side list, or the menu's Jump to spot).
function jumpTo(section) {
  section.scrollIntoView({ behavior: "smooth", block: "start" });
  section.tabIndex = -1; // so keyboard users continue reading from that heading
  section.focus({ preventScroll: true });
  // Near the end of a short brief the page can't scroll that section to the top, so
  // the clicked one is marked directly; scrolling by hand takes over from here.
  markedByClickAt = Date.now();
  markCurrentSection(section);
}

// The headings the left panel lists: the open brief's sections, or, on About and Privacy
// and Terms, the page's headings, big and small alike (like a brief's list).
function outlineSections() {
  const connected = (sections) => sections.filter((section) => section.isConnected);
  if (onHomePage()) return outputs.prep.result.hidden ? [] : connected(packOutlineSections);
  if (contentPage) return [...contentPage.querySelectorAll(":scope > h2, :scope > h3")];
  if (onSavedPage || onSettingsPage) return [];
  const briefOpen = currentTab === "research" && !outputs.research.result.hidden;
  return briefOpen ? connected(briefOutlineSections) : [];
}

// One entry for each heading, in a list; `onChoose` runs before the page goes there.
function outlineEntries(sections, onChoose = () => {}) {
  return sections.map((section) => {
    const button = element("button", "link-button", section.textContent);
    button.type = "button";
    button.addEventListener("click", () => {
      onChoose();
      jumpTo(section);
    });
    const item = element("li");
    item.append(button);
    return item;
  });
}

function showOutline() {
  showPageTitle();
  document.body.dataset.side = SIDE_PANELS_AT[currentPageAddress()] ?? "";
  const outline = $("#brief-outline");
  const sections = outlineSections();
  const title = onHomePage()
    ? "In this prep sheet"
    : contentPage
      ? "On this page"
      : "In this brief";
  $("#brief-outline-title").textContent = title;
  $("#jump-toggle-label").textContent = title;
  outline.hidden = !sections.length;
  if (outline.hidden) return;
  $("#brief-outline-list").replaceChildren(...outlineEntries(sections));
  markCurrentSection();
}

// The section being read is the last one whose heading has passed the top third of the
// screen, or the last section once the page is scrolled to its end (the last headings
// can't reach the top: the owner saw the list stop at Growth potential); it is shown in bold.
function markCurrentSection(chosen = null) {
  const sections = outlineSections();
  const atEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
  const current =
    chosen ||
    (atEnd && sections.at(-1)) ||
    sections.findLast((s) => s.getBoundingClientRect().top < window.innerHeight / 3);
  $("#brief-outline-list")
    .querySelectorAll("button")
    .forEach((button, i) => {
      const isCurrent = sections[i] === (current || sections[0]);
      // A long list (Privacy and Terms) scrolls by itself, so the bold entry stays in view.
      if (isCurrent && button.getAttribute("aria-current") !== "true")
        button.scrollIntoView({ block: "nearest" });
      button.setAttribute("aria-current", String(isCurrent));
    });
}

let markScheduled = false;
let markedByClickAt = 0;
window.addEventListener(
  "scroll",
  () => {
    if (markScheduled || $("#brief-outline").hidden || Date.now() - markedByClickAt < 1000) return;
    markScheduled = true;
    requestAnimationFrame(() => {
      markScheduled = false;
      markCurrentSection();
    });
  },
  { passive: true },
);

function savedBriefs() {
  try {
    return JSON.parse(localStorage.getItem(SAVED_KEY)) || [];
  } catch {
    return []; // storage blocked (private window) or unreadable: nothing saved
  }
}

function storeBriefs(briefs) {
  if (!briefs.length) {
    try {
      localStorage.removeItem(SAVED_KEY);
    } catch {
      // storage blocked: nothing was saved
    }
    return;
  }
  // A full browser storage drops the oldest briefs until the rest fit.
  for (let kept = briefs; kept.length; kept = kept.slice(0, -1)) {
    try {
      localStorage.setItem(SAVED_KEY, JSON.stringify(kept));
      return;
    } catch {
      // too big or blocked: try with one fewer
    }
  }
}

function saveBrief(brief) {
  // One per company whatever its capitals, as an account's are kept (accounts/briefs.py).
  const name = brief.company.toLowerCase();
  const others = savedBriefs().filter((saved) => saved.company.toLowerCase() !== name);
  storeBriefs([{ ...brief, savedAt: new Date().toISOString() }, ...others].slice(0, MAX_SAVED));
  showSavedBriefs();
}

function savedDate(iso) {
  return new Date(iso).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

// Where past briefs live: the signed-in account (saved by the server after each brief, on
// any device; 2026-10-28), or else this browser. Both answer the same four questions.
const BRIEFS_UNREACHABLE = "Couldn't reach your saved briefs. Please try again.";
const briefsRequest = (path, method = "GET") => requestJson(path, { method }, BRIEFS_UNREACHABLE);

const accountBriefs = {
  where: "Saved to your account, on any device. Opening one is free.",
  list: async () =>
    (await briefsRequest("/api/briefs")).briefs.map((b) => ({
      key: b.id,
      company: b.company,
      savedAt: b.saved_at,
      example: Boolean(b.example),
    })),
  open: async (item) => ({
    ...(await briefsRequest(`/api/briefs/${item.key}`)),
    savedAt: item.savedAt,
  }),
  remove: (item) => briefsRequest(`/api/briefs/${item.key}`, "DELETE"),
  removeAll: () => briefsRequest("/api/briefs", "DELETE"),
};

const browserBriefs = {
  where: "Saved in this browser only. Sign in to keep them on any device. Opening one is free.",
  list: async () =>
    savedBriefs().map((b) => ({
      key: b.company,
      company: b.company,
      savedAt: b.savedAt,
      example: Boolean(b.example),
    })),
  open: async (item) => savedBriefs().find((b) => b.company === item.key),
  remove: async (item) => storeBriefs(savedBriefs().filter((b) => b.company !== item.key)),
  removeAll: async () => storeBriefs([]),
};

const pastBriefs = () => (accessToken ? accountBriefs : browserBriefs);
let pastBriefsRequest = 0;

async function showSavedBriefs() {
  const place = pastBriefs();
  const request = ++pastBriefsRequest;
  const empty = $("#saved-briefs-empty");
  $("#saved-briefs-where").textContent = place.where;
  // Only a slow answer earns a message: a quick one would just flash it.
  const slow = setTimeout(() => {
    if (request !== pastBriefsRequest) return;
    empty.textContent = "Loading…";
    empty.hidden = false;
  }, 500);
  let items;
  try {
    items = await place.list();
  } catch (error) {
    if (request === pastBriefsRequest) {
      empty.textContent = error.message;
      empty.hidden = false;
    }
    return;
  } finally {
    clearTimeout(slow);
  }
  if (request !== pastBriefsRequest) return; // signed in or out meanwhile: a newer list is coming
  empty.textContent = "Briefs you research appear here.";
  empty.hidden = items.length > 0;
  // With nothing saved yet, one line is enough; where briefs are kept shows once there are some.
  $("#saved-briefs-where").hidden = items.length === 0;
  $("#saved-briefs-delete-all").hidden = items.length < 2;
  $("#saved-briefs-list").replaceChildren(...items.map((item) => pastBriefItem(place, item)));
}

// A real brief (AMD's) is a guest's first past brief: kept once in this browser like any
// other, so newer briefs push it down and deleting it is for good (2026-11-14). The
// server gives accounts theirs. If the server can't be reached, the next visit tries again.
const SAMPLE_GIVEN_KEY = "firmfinds.sampleBriefGiven";

async function giveSampleBrief() {
  try {
    if (localStorage.getItem(SAMPLE_GIVEN_KEY)) return;
  } catch {
    return; // storage blocked: nothing could be kept anyway
  }
  let sample;
  try {
    sample = await requestJson("/api/sample-brief", {}, "");
  } catch {
    return;
  }
  if (!sample.company) return;
  const { saved_at: savedAt, ...brief } = sample;
  const name = brief.company.toLowerCase();
  const briefs = savedBriefs();
  if (!briefs.some((saved) => saved.company.toLowerCase() === name)) {
    const when = (saved) => new Date(saved.savedAt).getTime();
    storeBriefs(
      [...briefs, { ...brief, savedAt, example: true }]
        .sort((a, b) => when(b) - when(a))
        .slice(0, MAX_SAVED),
    );
  }
  try {
    localStorage.setItem(SAMPLE_GIVEN_KEY, "1");
  } catch {
    // blocked meanwhile: offered again next visit, unless it's already in the list
  }
  if (!accessToken) showSavedBriefs();
}

function pastBriefItem(place, item) {
  const row = element("li");
  const name = item.example ? `${item.company} (Example)` : item.company;
  const open = element("button", "link-button", name);
  open.type = "button";
  open.append(element("span", "when", savedDate(item.savedAt)));
  open.addEventListener("click", async () => {
    try {
      const brief = await place.open(item);
      if (!brief) throw new Error("That brief isn't saved anymore.");
      if (briefsDrawer.open) briefsDrawer.close();
      showTab("research");
      showBrief(brief);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (error) {
      $("#saved-briefs-empty").textContent = error.message;
      $("#saved-briefs-empty").hidden = false;
    }
  });
  const forget = element("button", "link-button forget", "×");
  forget.type = "button";
  forget.setAttribute("aria-label", `Delete the brief on ${name}`);
  forget.addEventListener("click", async () => {
    forget.disabled = true;
    try {
      await place.remove(item);
    } finally {
      showSavedBriefs();
    }
  });
  row.append(open, forget);
  return row;
}

// "Menu" in the top bar (narrower screens; wide ones show the same beside the page) opens
// a panel with two parts (2026-10-30): Jump to spot, the open brief's sections, and
// Past briefs. The past-briefs list itself moves into the panel while it's open, so there
// is one list, and goes back when the panel closes.
const briefsDrawer = $("#briefs-drawer");
const savedBriefsHome = document.createComment("past briefs go back here");
$("#saved-briefs").before(savedBriefsHome);

// Too small for the side panels: In this brief and Your past briefs are in the menu.
const sidePanelsHidden = window.matchMedia("(max-width: 939px)");

$("#briefs-button").addEventListener("click", () => {
  if (sidePanelsHidden.matches) $("#briefs-drawer-list").append($("#saved-briefs"));
  showJumpList(false);
  showBriefsInMenu(false);
  briefsDrawer.showModal();
});

function showBriefsInMenu(open) {
  $("#briefs-toggle").setAttribute("aria-expanded", String(open));
  $("#briefs-drawer-list").hidden = !open;
  if (open) showSavedBriefs();
}

$("#briefs-toggle").addEventListener("click", () => {
  showBriefsInMenu($("#briefs-toggle").getAttribute("aria-expanded") !== "true");
});

// The open brief's sections, under "Jump to spot"; choosing one closes the menu and goes.
function showJumpList(open) {
  const sections = outlineSections();
  $("#jump-toggle").setAttribute("aria-expanded", String(open));
  $("#jump-list").hidden = !open || !sections.length;
  $("#jump-empty").hidden = !open || sections.length > 0;
  $("#jump-list").replaceChildren(...outlineEntries(sections, () => briefsDrawer.close()));
}

$("#jump-toggle").addEventListener("click", () => {
  showJumpList($("#jump-toggle").getAttribute("aria-expanded") !== "true");
});
briefsDrawer.addEventListener("close", () => savedBriefsHome.after($("#saved-briefs")));
// A click on the dimmed page beside the panel closes it, as people expect of a side panel.
briefsDrawer.addEventListener("click", (event) => {
  if (event.target === briefsDrawer) briefsDrawer.close();
});

$("#saved-briefs-delete-all").addEventListener("click", confirmDeleteAllBriefs);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// A link that opens in a new tab; only https addresses become links (saved cards come
// back from storage, so their addresses are checked here too).
function externalLink(url, text) {
  if (!/^https:\/\//i.test(url || "")) return element("span", "", text);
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
    .sort(
      (a, b) =>
        a.company.group - b.company.group || rank(a.company) - rank(b.company) || a.index - b.index,
    )
    .map(({ company }) => company);
}

// Sources are numbered in the order the cards show them, so [1], [2]… run top to bottom
// whatever the sort (internal ids looked random), on the Saved page too.
function sourceNumbers() {
  const numbers = new Map();
  return (source) => {
    if (!numbers.has(source.url)) numbers.set(source.url, numbers.size + 1);
    return numbers.get(source.url);
  };
}

function renderCompanies(list, companies, sortName, headings, criteria) {
  list.replaceChildren();
  const sorted = sortedCompanies(companies, sortName);
  const numberFor = sourceNumbers();
  sorted.forEach((company, index) => {
    if (index > 0 && company.group !== sorted[index - 1].group) {
      list.append(element("li", "group-heading", headings[company.group]));
    }
    list.append(companyCard(company, numberFor, criteria));
  });
}

function showCompanies({ criteria, headings, companies, note }) {
  const result = outputs.discover.freshResult();
  if (companies.length === 0) {
    result.append(
      element("h2", "", "No companies found"),
      element(
        "p",
        "",
        "The web sources didn't name companies matching this. Try a broader industry (e.g. “software”) or a larger area (e.g. “Illinois”).",
      ),
    );
    return;
  }
  result.append(
    element("h2", "", `${companies.length} companies: ${criteria}`),
    element("p", "muted", "Pick one to research. Numbers link to sources. ≈ marks an AI estimate."),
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
  select.addEventListener("change", () =>
    renderCompanies(list, companies, select.value, headings, criteria),
  );
  renderCompanies(list, companies, "best", headings, criteria);
  result.append(list);
}

function companyCard(company, numberFor, criteria) {
  const card = element("li", "company");
  const heading = element("div", "company-heading");
  heading.append(element("h3", "", company.name));
  const ok = company.site_status === "confirmed";
  const badge = element(
    "span",
    `badge ${ok ? "ok" : "warn"}`,
    company.site_label.replace(/^[✓⚠] /, ""),
  );
  heading.append(withTip(badge, SITE_TIPS[company.site_status]));
  card.append(heading);
  if (company.website)
    card.append(externalLink(company.website, company.website.replace("https://", "")));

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
    for (const [text, tipText] of notes)
      detail.append(" · ", withTip(element("span", "note", text), tipText));
    facts.append(element("dt", "", term), detail);
  };
  const doesNotes = company.maybe_services ? [["may be a services firm", MAYBE_SERVICES_TIP]] : [];
  add("What it does", fact(company.does, company.does_is_ai), doesNotes);
  const locationNotes = [];
  if (company.distance_miles != null) {
    const miles = company.distance_miles;
    locationNotes.push([
      miles < 5 ? "under 5 mi away" : `${miles.toLocaleString()} mi away`,
      DISTANCE_TIP,
    ]);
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

  const actions = element("div", "job-actions");
  if (company.research_website) {
    const button = element("button", "primary small", `Research ${company.name} →`);
    button.type = "button";
    button.addEventListener("click", () => researchCompany(company.name, company.research_website));
    actions.append(button);
  } else {
    card.append(
      element("p", "muted small", "Research needs a confirmed website, so it isn't offered here."),
    );
  }
  const jobs = element("button", "small", `Jobs at ${company.name} →`);
  jobs.type = "button";
  jobs.addEventListener("click", () => findJobsAt(company.name, company.website || ""));
  actions.append(jobs, savedCompanies.button(companyToSave(company, criteria)));
  card.append(actions);
  return card;
}

// What Save keeps of a card: its facts as shown (≈ marks an AI estimate) and the search.
function companyToSave(company, criteria) {
  const shown = (value, isEstimate) => (value && isEstimate ? `≈ ${value}` : value || "");
  return {
    name: company.name,
    website: company.website || "",
    research_website: company.research_website || "",
    does: shown(company.does, company.does_is_ai),
    location: shown(company.location, company.location_is_ai),
    employees: shown(company.employees, company.employees_is_ai),
    search: criteria || "",
    card: company,
  };
}

// ----- Your past searches -----
// (2026-11-09): Find companies and Find jobs keep their past runs like Your past briefs.
// Signed in, the server keeps them (accounts/past_searches.py); guests' stay in this browser.
// Opening one shows its results again and never spends a use.

const MAX_PAST_SEARCHES = 10; // of each tool, as the server keeps (MAX_PER_TOOL)
const MAX_JOBS_KEPT = 50; // of a search, as the server keeps (MAX_JOBS_KEPT)
const PAST_SEARCHES_UNREACHABLE = "Couldn't reach your past searches. Please try again.";

function fillCompanySearch(form) {
  const fields = $("#discover-form");
  fields.industry.value = form.industry;
  fields.location.value = form.location;
  fields.size.value = form.size;
}

function fillJobSearch(form) {
  $("#job-field").value = form.field;
  $("#job-company").value = form.company;
  $("#job-website").value = form.website;
  $("#job-country").value = form.country;
  fillSalaryBands();
  $("#job-salary").value = form.salary;
  $("#job-level").value = form.level;
}

const SEARCH_TOOLS = {
  companies: {
    output: () => outputs.discover,
    form: $("#discover-form"),
    fill: fillCompanySearch,
    show: (results) => showCompanies(results),
    button: "Find companies",
    empty: "Company searches you run appear here.",
  },
  jobs: {
    output: () => outputs.jobs,
    form: $("#jobs-form"),
    fill: fillJobSearch,
    show: (results) => showJobs(results),
    button: "Find jobs",
    empty: "Job searches you run appear here.",
  },
};
const searchRequests = { companies: 0, jobs: 0 };

function searchesInBrowser(tool) {
  const key = `firmfinds.pastSearches.${tool}`;
  const stored = () => {
    try {
      return JSON.parse(localStorage.getItem(key)) || [];
    } catch {
      return []; // storage blocked (private window) or unreadable: nothing kept
    }
  };
  // A full browser storage drops the oldest searches until the rest fit.
  const store = (searches) => {
    for (let kept = searches; ; kept = kept.slice(0, -1)) {
      try {
        if (kept.length) localStorage.setItem(key, JSON.stringify(kept));
        else localStorage.removeItem(key);
        return;
      } catch {
        if (!kept.length) return; // blocked: nothing can be kept
      }
    }
  };
  return {
    where: "Saved in this browser only. Sign in to keep them on any device. Opening one is free.",
    list: async () => stored(),
    open: async (item) => stored().find((search) => search.key === item.key),
    remove: async (item) => store(stored().filter((search) => search.key !== item.key)),
    removeAll: async () => store([]),
    keep: (search) =>
      store(
        [search, ...stored().filter((old) => old.key !== search.key)].slice(0, MAX_PAST_SEARCHES),
      ),
  };
}

function searchesInAccount(tool) {
  const address = (item) => `/api/past-searches/${item.id}`;
  return {
    where: "Saved to your account, on any device. Opening one is free.",
    list: async () =>
      (await requestJson(`/api/past-searches?tool=${tool}`, {}, PAST_SEARCHES_UNREACHABLE)).items,
    open: (item) => requestJson(address(item), {}, PAST_SEARCHES_UNREACHABLE),
    remove: (item) => requestJson(address(item), { method: "DELETE" }, PAST_SEARCHES_UNREACHABLE),
    removeAll: () =>
      requestJson(
        `/api/past-searches?tool=${tool}`,
        { method: "DELETE" },
        PAST_SEARCHES_UNREACHABLE,
      ),
  };
}

const pastSearches = (tool) => (accessToken ? searchesInAccount(tool) : searchesInBrowser(tool));

// After a search: a guest's is kept here; an account's was kept by the server as it answered.
function rememberSearch(tool, answer) {
  const { past_search: about, ...results } = answer;
  if (!about) return;
  if (!accessToken) {
    if (results.jobs) results.jobs = results.jobs.slice(0, MAX_JOBS_KEPT);
    searchesInBrowser(tool).keep({
      ...about,
      results,
      saved_at: new Date().toISOString(),
    });
  }
  showPastSearches(tool);
}

async function reopenSearch(tool, place, item) {
  const { output, form, fill, show, button } = SEARCH_TOOLS[tool];
  if (stillRunning(output(), form)) return;
  const empty = $(`#past-searches-${tool}-empty`);
  try {
    const search = await place.open(item);
    if (!search) throw new Error("That search isn't saved anymore.");
    formError(form, "");
    fill(search.form);
    show(search.results);
    output().result.prepend(
      element(
        "p",
        "notice",
        `Searched ${savedDate(search.saved_at)}. Press ${button} to search again.`,
      ),
    );
    output().scrollToResult();
  } catch (error) {
    empty.textContent = error.message;
    empty.hidden = false;
  }
}

function pastSearchItem(tool, place, item) {
  const row = element("li");
  const open = element("button", "link-button", item.label);
  open.type = "button";
  open.append(element("span", "when", savedDate(item.saved_at)));
  open.addEventListener("click", () => reopenSearch(tool, place, item));
  const forget = element("button", "link-button forget", "×");
  forget.type = "button";
  forget.setAttribute("aria-label", `Delete the search for ${item.label}`);
  forget.addEventListener("click", async () => {
    forget.disabled = true;
    try {
      await place.remove(item);
    } finally {
      showPastSearches(tool);
    }
  });
  row.append(open, forget);
  return row;
}

async function showPastSearches(tool) {
  const part = (name) => $(`#past-searches-${tool}-${name}`);
  const place = pastSearches(tool);
  const request = ++searchRequests[tool];
  part("where").textContent = place.where;
  let items;
  try {
    items = await place.list();
  } catch (error) {
    if (request === searchRequests[tool]) {
      part("empty").textContent = error.message;
      part("empty").hidden = false;
    }
    return;
  }
  if (request !== searchRequests[tool]) return; // signed in or out meanwhile
  part("empty").textContent = SEARCH_TOOLS[tool].empty;
  part("empty").hidden = items.length > 0;
  part("where").hidden = items.length === 0;
  part("delete-all").hidden = items.length < 2;
  part("list").replaceChildren(...items.map((item) => pastSearchItem(tool, place, item)));
}

function showAllPastSearches() {
  for (const tool of Object.keys(SEARCH_TOOLS)) showPastSearches(tool);
}

for (const tool of Object.keys(SEARCH_TOOLS)) {
  $(`#past-searches-${tool}-delete-all`).addEventListener("click", () => {
    confirmScreen({
      title: "Delete all these searches?",
      message: accessToken
        ? "Every past search from this tool will be deleted, on all your devices. This can't be undone."
        : "Every past search from this tool in this browser will be deleted. This can't be undone.",
      confirmLabel: "Delete all",
      action: async () => {
        try {
          await pastSearches(tool).removeAll();
        } finally {
          showPastSearches(tool);
        }
      },
    });
  });
}

// ----- Hover previews -----
// Hover (or keyboard focus) shows a preview; clicking acts. On touch screens, which
// can't hover, the first tap on a citation shows the preview and the second opens it.

const canHover = window.matchMedia("(hover: hover)").matches;
const tip = element("div", "tip");
tip.id = "tip";
tip.setAttribute("role", "tooltip");
tip.hidden = true;
// Inside <main>, so it belongs to a landmark (the page check's accessibility rules).
$("#main").append(tip);
let tipTarget = null;
let briefSources = {};

const STAGE_TIPS = {
  "Reading the company's website":
    "Reading its homepage, about, partners, and contact pages, so we research the right company.",
  "Planning the searches":
    "Choosing what to search for: products, finances, news, deals, and people.",
  "Searching the web": "Running several web searches at the same time.",
  "Choosing the best sources":
    "Keeping the most relevant pages, preferring the company's own and recent ones.",
  "Reading the sources": "Reading the full text of the chosen pages.",
  "Understanding the business":
    "An AI analyst finds what the company does and how it makes money, with sources.",
  "Checking the finances":
    "An AI analyst collects reported figures and keeps them apart from estimates.",
  "Looking for news and deals":
    "An AI analyst finds recent news, acquisitions, and partnerships, with dates.",
  "Finding the right people": "An AI analyst finds leaders and official ways to reach the company.",
  "Writing the brief": "An AI writer turns the sourced facts into the brief.",
  "Checking every claim has a source":
    "Removes anything without a source and any number not found in a source.",
  "Fact-checking claims against their sources":
    "An AI fact-checker reads each claim's cited sources and removes claims they don't support.",
  Formatting: "Adding the source list and freshness warnings.",
  "Reading company lists": "Reading the top pages that list companies.",
  "Collecting companies": "An AI lists every company the sources name.",
  Shortlisting: "Removing duplicates and obvious consultancies, keeping the most promising.",
  "Estimating location and size":
    "An AI estimates where each company is based and how big it is, where the sources didn't say.",
  "Checking what each company does":
    "An AI checks whether each one sells its own software or provides services.",
  "Finding websites": "An AI suggests homepages for companies that have none.",
  "Visiting websites": "Opening each website to confirm it's the right company.",
};

const SITE_TIPS = {
  confirmed: "We opened this website and found the company's name on it.",
  blocked: "The site refused our automatic visit. It may still be right: open it to check.",
  unreachable: "The site didn't open when we tried. It may be down or have moved.",
  redirected:
    "This website now sends visitors to another company's site, which often means it was acquired.",
  name_not_on_page: "We found a website, but it didn't mention this company, so it isn't shown.",
  name_not_in_address:
    "The suggested website didn't open and doesn't contain the company's name, so it isn't shown.",
  missing: "No source listed a website, and we couldn't confirm one.",
};

const SIZE_TIPS = {
  in_range: "The company's size overlaps the range you picked.",
  outside_range:
    "The company's size is outside the range you picked. It's still listed in case it's useful.",
};

const AI_ESTIMATE_TIP = "An AI estimate. No source stated this, so it may be out of date.";
const DISTANCE_TIP =
  "Straight-line distance to the company's headquarters, from the AI's estimate of where it is.";
const OUTSIDE_AREA_TIP = "The AI estimates this company is based elsewhere, so it's ranked lower.";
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
// - hover: opens after 0.4 seconds (1 second felt slow, the owner 2026-10-27), closes when the
//   mouse leaves;
// - click: opens at once and stays open ("pinned") until a click elsewhere, Escape, or
//   scrolling. A click never closes a preview, so clicking again always shows it;
// - keyboard focus (Tab): opens at once, closes when focus moves on.
const HOVER_DELAY_MS = 400;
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
    button.dataset.tip = copied
      ? "Copied ✓"
      : "Couldn't copy. Select the text and copy it instead.";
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

// ----- Find on this page -----
// The top bar's search icon works like Ctrl+F (2026-10-28): every match on the page
// is highlighted, Enter or ↓ goes to the next one, Shift+Enter or ↑ to the previous one.
// Browsers don't let a page open their own find bar, so this is the page's own.

const FIND_ROOTS = [
  "main",
  "#brief-outline",
  "#saved-briefs",
  "#side-saved-companies",
  "#side-saved-jobs",
  "#past-searches-companies",
  "#past-searches-jobs",
  ".page-header",
  ".page-footer",
];
let findMatches = [];
let findIndex = -1;

function visibleTextNodes(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) =>
      node.textContent.trim() && node.parentElement.checkVisibility()
        ? NodeFilter.FILTER_ACCEPT
        : NodeFilter.FILTER_REJECT,
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  return nodes;
}

function findOnPage(query) {
  findMatches = [];
  const needle = query.trim().toLowerCase();
  if (needle) {
    for (const root of FIND_ROOTS.map((selector) => $(selector)).filter(Boolean)) {
      for (const node of visibleTextNodes(root)) {
        const text = node.textContent.toLowerCase();
        for (
          let at = text.indexOf(needle);
          at !== -1;
          at = text.indexOf(needle, at + needle.length)
        ) {
          const range = new Range();
          range.setStart(node, at);
          range.setEnd(node, at + needle.length);
          findMatches.push(range);
        }
      }
    }
  }
  findIndex = findMatches.length ? 0 : -1;
  showFindMatch();
}

function showFindMatch() {
  const count = $("#find-count");
  const query = $("#find-input").value.trim();
  count.textContent = !query
    ? ""
    : findMatches.length
      ? `${findIndex + 1} of ${findMatches.length}`
      : "No matches";
  if (!window.CSS?.highlights) return; // older browsers: the count still works
  CSS.highlights.set("find-match", new Highlight(...findMatches));
  const current = findMatches[findIndex];
  CSS.highlights.set("find-current", new Highlight(...(current ? [current] : [])));
  if (!current) return;
  const box = current.getBoundingClientRect();
  if (box.top < 80 || box.bottom > window.innerHeight - 20) {
    window.scrollBy({ top: box.top - window.innerHeight / 3, behavior: "smooth" });
  }
}

function stepFind(direction) {
  // The page may have changed (a brief finished): search again if a match went away.
  if (findMatches.some((range) => !range.startContainer.isConnected))
    findOnPage($("#find-input").value);
  if (!findMatches.length) return;
  findIndex = (findIndex + direction + findMatches.length) % findMatches.length;
  showFindMatch();
}

function openFind(open) {
  $("#find-bar").hidden = !open;
  $("#find-button").setAttribute("aria-expanded", String(open));
  if (open) {
    $("#find-input").focus();
    $("#find-input").select();
    findOnPage($("#find-input").value);
  } else {
    findMatches = [];
    window.CSS?.highlights?.clear();
    $("#find-button").focus();
  }
}

$("#find-button").addEventListener("click", () => openFind($("#find-bar").hidden));
$("#find-close").addEventListener("click", () => openFind(false));
$("#find-previous").addEventListener("click", () => stepFind(-1));
$("#find-input").addEventListener("input", (event) => findOnPage(event.target.value));
$("#find-bar").addEventListener("submit", (event) => {
  event.preventDefault();
  stepFind(1);
});
$("#find-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.shiftKey) {
    event.preventDefault();
    stepFind(-1);
  } else if (event.key === "Escape") {
    event.preventDefault();
    openFind(false);
  }
});

// ----- Accounts and uses left -----
// Sign-in happens between the page and Supabase; the server only checks the token we send.

let auth = null; // Supabase's sign-in client, when the server has sign-in settings
let accessToken = null;
let uses = null; // the latest /api/limits answer
const signInDialog = $("#sign-in-dialog");
let signInOver = null; // the address of the page behind the sign-in pop-up, while it's open
let signInAddedToHistory = false; // false when someone arrived at /sign-in by a link
let settingNewPassword = false; // arrived from a password-reset email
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
  if (uses.searching_paused) {
    line.textContent = ""; // uses left this hour don't matter while research is paused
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

const USES_UNREACHABLE = "Couldn't load your remaining uses.";

async function refreshUses() {
  try {
    uses = await requestJson("/api/limits", {}, USES_UNREACHABLE);
  } catch (error) {
    uses = { error: error.status ? error.message : USES_UNREACHABLE };
  }
  showUses();
  showSignInUses();
  showDashboardButton();
  showSearchingPaused(Boolean(uses?.searching_paused));
  // Keep "in N min" current, and fetch again when the next use comes back. A refused or
  // failed check is tried again in 30 seconds, or Dashboard would stay hidden until the
  // next sign-in.
  clearInterval(usesTimer);
  if (uses.error) {
    usesTimer = setInterval(refreshUses, 30000);
  } else if (uses.next_back_at) {
    usesTimer = setInterval(() => {
      if (Date.now() >= new Date(uses.next_back_at)) refreshUses();
      else showUses();
    }, 30000);
  }
}

// When the month's web searches are used up, Research and Find companies say so before
// anyone tries, their buttons are off, and the note points to what still works (on
// 2026-10-30): Find jobs and Ask your briefs don't search the web.
function showSearchingPaused(paused) {
  for (const name of ["research", "discover", "prep"]) {
    const panel = panels[name].querySelector(".panel");
    panel.querySelector(".searching-paused")?.remove();
    panels[name].querySelector("button[type=submit]").disabled = paused || outputs[name].running;
    $(`#${name}-example`).disabled = paused; // "Try an example" would only be refused
    if (!paused) continue;
    const note = element("div", "notice searching-paused");
    note.setAttribute("role", "status");
    note.append(
      element(
        "p",
        "",
        "New research is paused: FirmFinds has used this month's free web searches. It works again when the monthly allowance resets.",
      ),
    );
    const still = element("p", "searching-paused-still", "These still work: ");
    for (const [tab, label] of [
      ["jobs", "Find jobs"],
      ["ask", "Ask your briefs"],
    ]) {
      const go = element("button", "link-button", label);
      go.type = "button";
      go.addEventListener("click", () => showTab(tab));
      still.append(go, " ");
    }
    still.append("and your past briefs.");
    note.append(still);
    panel.prepend(note);
  }
}

// The quality dashboard has no page of its own: admins get a Dashboard entry in the menu
// (2026-10-30), which the server's "admin" field turns on for them only, and
// dashboard.js loads when it's clicked. A refused or failed check (such as "too many
// requests" from several open tabs) leaves the entry as it was; signing out hides it.
function showDashboardButton() {
  if (uses?.error) return;
  const admin = Boolean(accessToken && uses?.admin);
  const inMenu = $("#menu-dashboard");
  inMenu.hidden = !admin;
  if (!admin) {
    inMenu.replaceChildren();
    return;
  }
  if (inMenu.firstChild) return;
  const entry = element("button", "menu-toggle");
  // Material Design's "assignment" (clipboard) icon, like the menu's others (index.html).
  entry.innerHTML =
    '<svg class="menu-icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="currentColor"><path d="M19 3h-4.18C14.4 1.84 13.3 1 12 1c-1.3 0-2.4.84-2.82 2H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm-7 0c.55 0 1 .45 1 1s-.45 1-1 1-1-.45-1-1 .45-1 1-1zm2 14H7v-2h7v2zm3-4H7v-2h10v2zm0-4H7V7h10v2z"/></svg><span class="menu-label">Dashboard</span>';
  entry.type = "button";
  entry.id = "dashboard-button";
  entry.addEventListener("click", async () => {
    if (briefsDrawer.open) briefsDrawer.close();
    const { openDashboard } = await import("/static/dashboard.js");
    openDashboard(signedInHeaders());
  });
  inMenu.replaceChildren(entry);
}

function showAccount(session) {
  $("#sign-in-button").hidden = !auth || Boolean(session);
  $("#sign-out-button").hidden = !session;
  if (!session) $("#menu-dashboard").hidden = true;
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
  "forgot-password": "Reset your password",
};

// The dialog's views: signing in, creating an account, asking for a password-reset link
// (its own screen with only an email box; 2026-11-14), or setting a new password.
function showView(view) {
  $("#sign-in-choices").hidden = view === "new-password" || view === "forgot-password";
  $("#sign-in-form").hidden = view !== "sign-in";
  $("#sign-up-form").hidden = view !== "sign-up";
  $("#new-password-form").hidden = view !== "new-password";
  $("#forgot-password-form").hidden = view !== "forgot-password";
  $("#sign-in-title").textContent = VIEW_TITLES[view];
  signInMessage("");
  const firstBox = {
    "sign-in": "#sign-in-email",
    "sign-up": "#sign-up-email",
    "forgot-password": "#forgot-email",
  }[view];
  if (firstBox) $(firstBox).focus();
}

for (const link of document.querySelectorAll("[data-view]")) {
  link.addEventListener("click", () => {
    history.replaceState({}, "", signInAddresses[link.dataset.view]);
    showView(link.dataset.view);
  });
}

function showSignInUses() {
  if (!uses || uses.error) return;
  $("#signed-in-uses").textContent = uses.signed_in_allowed;
  if (!uses.signed_in) $("#guest-uses").textContent = uses.allowed;
}

function showSignInPopup() {
  signInOver ??= currentPageAddress();
  showSignInUses();
  if (!signInDialog.open) signInDialog.showModal();
  const view = location.pathname === signInAddresses["sign-up"] ? "sign-up" : "sign-in";
  showView(settingNewPassword ? "new-password" : view);
}

function openSignIn(view = "sign-in") {
  if (briefsDrawer.open) briefsDrawer.close();
  settingNewPassword = view === "new-password";
  if (!atSignInAddress()) {
    signInOver = currentPageAddress();
    signInAddedToHistory = true;
    history.pushState({}, "", signInAddresses[view] ?? signInAddresses["sign-in"]);
  }
  showSignInPopup();
}

// Closing puts back the address of the page behind. Opened by a link from elsewhere, there's
// nothing to go Back to, so the address is swapped instead.
signInDialog.addEventListener("close", () => {
  settingNewPassword = false;
  passwordResetFromLink = null;
  $("#new-password-intro").textContent = NEW_PASSWORD_INTRO;
  if (!atSignInAddress()) return; // Back closed it, and the address has already changed
  if (signInAddedToHistory) return history.back();
  history.replaceState({}, "", signInOver);
  signInOver = null;
});

// Runs a Supabase sign-in call, showing its error in the dialog, or `done` on success
// (without `done`, success closes the dialog). Says whether it succeeded.
async function tryAuth(call, done) {
  if (!auth) {
    signInMessage(
      "Accounts aren't available right now. You can keep using FirmFinds without one.",
      true,
    );
    return false;
  }
  signInMessage("Working…");
  const { error } = await call();
  if (error) {
    signInMessage(error.message, true);
    return false;
  }
  if (done) signInMessage(done);
  else signInDialog.close();
  return true;
}

// A short note on the page for a few seconds, for something finished in a closed dialog.
let toastTimer;
function showToast(text) {
  const toast = $("#toast");
  toast.textContent = text;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (toast.hidden = true), 5000);
}

function emailEntered(input = $("#sign-in-email")) {
  const email = input.value.trim();
  if (!email) {
    signInMessage("Enter your email in the box above first, then try again.", true);
    input.setAttribute("aria-invalid", "true"); // outlines the box that needs filling
    input.addEventListener("input", () => input.removeAttribute("aria-invalid"), { once: true });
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
    tryAuth(() => {
      try {
        sessionStorage.setItem(SIGN_IN_STARTED_HERE, "1"); // so coming back isn't questioned
      } catch {
        // blocked storage: the page will ask "Continue as…?" on the way back
      }
      return auth.auth.signInWithOAuth({
        provider: button.dataset.provider,
        options: { redirectTo: location.origin },
      });
    }),
  );
}

$("#sign-in-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const email = emailEntered();
  if (!email) return;
  const password = $("#sign-in-password").value;
  if (!password) {
    signInMessage("Enter your password, or use “Forgot password?”.", true);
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
  else if (data.session)
    signInDialog.close(); // signed in straight away
  else signInMessage("Check your email and click the link to confirm your account.");
});

// Its own screen, starting with the email already typed on Sign in.
$("#forgot-password").addEventListener("click", () => {
  $("#forgot-email").value = $("#sign-in-email").value.trim();
  showView("forgot-password");
});

$("#forgot-password-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const email = emailEntered($("#forgot-email"));
  if (!email) return;
  tryAuth(
    () => auth.auth.resetPasswordForEmail(email, { redirectTo: location.origin }),
    "Check your email for a link to set a new password.",
  );
});

// Once saved, the screen closes by itself and a note says so (2026-11-14).
$("#new-password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const password = passwordEntered($("#new-password"));
  if (!password) return;
  // Typed twice, like Create account, so a typo can't lock anyone out (2026-11-14).
  if ($("#new-password-confirm").value !== password) {
    signInMessage("The two passwords don't match. Please type the new password again.", true);
    $("#new-password-confirm").value = "";
    $("#new-password-confirm").focus();
    return;
  }
  const saved = await tryAuth(async () => {
    if (passwordResetFromLink) {
      const { error } = await auth.auth.setSession(passwordResetFromLink);
      if (error) return { error: new Error(LINK_FAILED) };
      passwordResetFromLink = null;
    }
    return auth.auth.updateUser({ password });
  });
  if (saved) showToast("Your new password is saved. You're signed in.");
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

// A sign-in that arrives in the page's address, as email links and Google or GitHub
// sign-ins do. The page used to accept any it found, so a link made from someone else's
// account signed the visitor in to it silently, and what they researched next was saved
// where the link's sender could read it (security cycle 2, 2026-11-11). Now the page asks
// first, naming the account, unless this browser started the sign-in itself.
const SIGN_IN_STARTED_HERE = "firmfinds-sign-in-started";

function signInFromAddress() {
  const sent = new URLSearchParams(location.hash.slice(1));
  const [access_token, refresh_token] = [sent.get("access_token"), sent.get("refresh_token")];
  const failed = Boolean(sent.get("error_code") || sent.get("error_description"));
  if (!failed && !(access_token && refresh_token)) return null;
  history.replaceState({}, "", location.pathname + location.search); // out of the address
  return { failed, access_token, refresh_token, newPassword: sent.get("type") === "recovery" };
}

// An email link works once and for a short time; some mail apps open it before you do.
const LINK_FAILED =
  "That link has expired or was already used. Enter your email and press Forgot password? " +
  "to get a new one, or sign in with your password.";
const NEW_PASSWORD_INTRO = $("#new-password-intro").textContent;
let passwordResetFromLink = null; // the link's sign-in, used only when a new password is saved

function startedHere() {
  try {
    const started = sessionStorage.getItem(SIGN_IN_STARTED_HERE);
    sessionStorage.removeItem(SIGN_IN_STARTED_HERE);
    return Boolean(started);
  } catch {
    return false; // blocked storage: ask, to be safe
  }
}

function linkFailed() {
  openSignIn();
  signInMessage(LINK_FAILED, true);
}

async function offerSignInFromLink({ failed, access_token, refresh_token, newPassword }) {
  if (failed) return linkFailed();
  const signIn = async () => {
    const { error } = await auth.auth.setSession({ access_token, refresh_token });
    if (error) throw new Error("That link didn't work. Please sign in with your password.");
  };
  if (!newPassword && startedHere()) return signIn().catch(linkFailed);
  const { data } = await auth.auth.getUser(access_token);
  const email = data?.user?.email;
  if (!email) return linkFailed();
  if (newPassword) {
    // A password-reset link opens its own screen, naming the account. Nothing is signed
    // in until a new password is saved.
    passwordResetFromLink = { access_token, refresh_token };
    openSignIn("new-password");
    $("#new-password-intro").textContent = `Choose a new password for ${email}.`;
    $("#new-password").focus();
    return;
  }
  confirmScreen({
    title: `Continue as ${email}?`,
    message: "This link signs you in to that FirmFinds account. Continue only if it's yours.",
    confirmLabel: "Continue",
    danger: false,
    action: signIn,
  });
}

async function setUpAccounts() {
  const fromLink = signInFromAddress();
  let settings = {};
  try {
    settings = await (await fetch("/api/settings")).json();
  } catch {
    // No sign-in settings: everyone uses the app as a guest.
  }
  if (settings.supabase_url && settings.supabase_key && window.supabase) {
    auth = window.supabase.createClient(settings.supabase_url, settings.supabase_key, {
      auth: { detectSessionInUrl: false }, // offerSignInFromLink asks first
    });
    showSwitchedOnProviders(settings);
    let signedInAs; // whose settings, uses, and briefs are showing (undefined: nobody's yet)
    auth.auth.onAuthStateChange((event, session) => {
      // Fires on page load (twice), sign-in, sign-out, each token refresh, and each time
      // the tab comes back into view. Only a different account reloads what's shown: the
      // repeats once asked for "uses left" so often it was refused, hiding Dashboard.
      accessToken = session?.access_token ?? null;
      showAccount(session);
      showSettingsAccount();
      showAskSignIn();
      if (event === "PASSWORD_RECOVERY") openSignIn("new-password");
      else if (session && !settingNewPassword && signInDialog.open) signInDialog.close();
      const account = session?.user?.id ?? null;
      if (account === signedInAs) return;
      signedInAs = account;
      loadAccountSettings();
      refreshUses();
      showSavedBriefs(); // the account's briefs when signed in, this browser's when not
      window.showSavedPacks?.(); // prep.js, once it has loaded
      showAllPastSearches();
      savedJobs.show(); // likewise
      savedCompanies.show();
    });
    if (fromLink) offerSignInFromLink(fromLink);
  } else {
    showAccount(null);
    refreshUses();
    showSavedBriefs();
    showAllPastSearches();
    savedJobs.show();
    savedCompanies.show();
  }
}

setUpAccounts();
giveSampleBrief();
showPage();
if (atSignInAddress()) showSignInPopup();
