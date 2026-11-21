// FirmFinds: paste a job, get a cited prep sheet, with live progress (prep.js), plus the
// pages around it: About, Privacy and Terms, Settings, and signing in.
// The server streams events (step, pack, error, done); see web/app.py.

const $ = (selector) => document.querySelector(selector);

// ----- Pages -----
// The home page (/), About and Privacy and Terms come from the server with their content
// in the page (#page-content); Settings is drawn here; the sign-in pop-up's two addresses
// open over the home page. The old site's four tools, which had tabs here, are on the
// archive/old-tools branch since 2026-11-17.

const panels = { prep: $("#panel-prep") }; // home.js moves it into the home page
const contentAddresses = ["/", "/about", "/legal"];
// The sign-in pop-up's two addresses. It opens over whatever page is showing.
const signInAddresses = { "sign-in": "/sign-in", "sign-up": "/create-account" };
const atSignInAddress = () => Object.values(signInAddresses).includes(location.pathname);
// The page's content from the server; only hidden while Settings shows in front of it.
const contentPage = $("#page-content");
// The sign-in addresses show the home page behind the pop-up.
const contentPageAddress = atSignInAddress() ? "/" : location.pathname;
const serverTitle = document.title; // this address's own title, from the server
let onSettingsPage = location.pathname === "/settings";
const shownContent = () => (contentPage && !contentPage.hidden ? contentPage : null);
const onHomePage = () => shownContent()?.classList.contains("home-page") === true;
let packTitle = ""; // of the open prep sheet ("Intern at Acme"), for the browser tab's title

// Shows Settings when the address names it; the other pages are already showing.
function showPage() {
  $("#settings-page").hidden = !onSettingsPage;
  if (onSettingsPage) {
    settingsStatus("");
    showSettings();
  }
  showOutline();
}

// Names the open prep sheet in the browser tab, so several open tabs can be told apart.
function showPageTitle() {
  if (document.body.classList.contains("dashboard-open")) return; // it names itself
  if (onHomePage() && !outputs.prep.result.hidden && packTitle)
    document.title = `${packTitle} · FirmFinds`;
  else if (onSettingsPage) document.title = "Settings · FirmFinds";
  else document.title = serverTitle;
}

// The address of the page showing, even with the sign-in pop-up's address in the bar.
function currentPageAddress() {
  return onSettingsPage ? "/settings" : contentPageAddress;
}

// Shows whatever the address names.
function followAddress() {
  closeDashboardView(false); // Back, or another page, leaves the dashboard
  if (atSignInAddress()) return showSignInPopup();
  // Back from the sign-in pop-up: the page behind it never changed.
  const backFromPopup = signInOver === location.pathname;
  signInOver = null;
  if (signInDialog.open) signInDialog.close();
  if (backFromPopup) return;
  // Another page's content comes from the server.
  const ownContent = contentPage && contentPageAddress === location.pathname;
  if (contentAddresses.includes(location.pathname) && !ownContent) return location.reload();
  // Settings shows in front of the page's content, which is only hidden meanwhile, with
  // Prep for a job and its run (home.js): coming back shows it as it was. Loading the home
  // page again lost a prep sheet still being built, and a guest's use with it (debug
  // round, 2026-11-21).
  onSettingsPage = location.pathname === "/settings";
  if (contentPage) contentPage.hidden = onSettingsPage;
  placeSidePanels();
  showPage();
}

function goTo(path) {
  history.pushState({}, "", path);
  followAddress();
  window.scrollTo({ top: 0 });
}

window.addEventListener("popstate", followAddress);

// The side lists (the page's sections, Your prep sheets) start below the band a page opens
// with (the home page's landing, a text page's title) and move up with the page until they
// reach the top bar, where they stay (2026-11-18: the home page's headline sat level
// with the saved sheets beside it).
function placeSidePanels() {
  const band = shownContent()?.querySelector(".page-band");
  const underBar = $(".top-bar").getBoundingClientRect().height + 24;
  const belowBand = band ? band.getBoundingClientRect().bottom + 24 : 0;
  document.documentElement.style.setProperty("--side-top", `${Math.max(belowBand, underBar)}px`);
}
// Also when the band changes size: the job box moving into the landing, fonts loading, the
// posting as read growing the box.
const bandWatcher = new ResizeObserver(placeSidePanels);
const pageBand = contentPage?.querySelector(".page-band");
if (pageBand) bandWatcher.observe(pageBand);
placeSidePanels();
window.addEventListener("scroll", placeSidePanels, { passive: true });
window.addEventListener("resize", placeSidePanels);

// The logo and the menu's Home go back to the home page from anywhere else, and to its top
// on the home page.
for (const homeLink of [$("#home-link"), $("#menu-home-button")]) {
  homeLink.addEventListener("click", (event) => {
    event.preventDefault();
    if (menuDrawer.open) menuDrawer.close();
    if (closeDashboardView() && currentPageAddress() === "/") return;
    if (currentPageAddress() !== "/") goTo("/");
    else window.scrollTo({ top: 0, behavior: scrollMotion() });
  });
}

// Smooth scrolling, unless the reader or their device asks for less motion.
const scrollMotion = () =>
  document.documentElement.dataset.motion === "reduce" ||
  window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ? "auto"
    : "smooth";

// ----- Talking to the server -----

const ASLEEP =
  "Couldn't reach FirmFinds. It may be waking up, which takes about a minute. Please try again soon.";
const OFFLINE = "Couldn't reach FirmFinds. Check your connection, then try again.";
const CUT_OFF =
  "The connection to FirmFinds dropped before this finished. Please try again in a minute.";
const STILL_RUNNING =
  "This prep sheet is still being built. Please wait for it to finish, then try again.";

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

// ----- A run's progress, error, and result -----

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
    packOutlineSections = [];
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
    this.result.replaceChildren();
    this.result.hidden = false;
    return this.result;
  }

  // The progress, the error and the result, in the page's order.
  parts() {
    return [this.status, this.error, this.result];
  }

  // Scrolls to the result only while the home page shows, so a run can't move another page.
  scrollToResult() {
    if (onHomePage()) this.result.scrollIntoView({ behavior: scrollMotion(), block: "start" });
  }

  // Disables the form's button and Clear while the run works.
  setBusy(busy) {
    this.running = busy;
    const button = panels[this.name].querySelector("button[type=submit]");
    button.dataset.label ||= button.textContent;
    button.disabled = busy;
    panels[this.name].querySelector("[data-clear]").disabled = busy;
    button.textContent = busy ? "Working…" : button.dataset.label;
  }
}

const outputs = { prep: new RunOutput("prep") };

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

// Says so and returns true while the run is going (Enter in the box can still submit).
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
  // `handlers.error`, if given, runs after the error is shown, with all the server sent.
  const { error: onError, ...more } = handlers;
  try {
    await streamRun(url, {
      plan: ({ steps }) => output.setTotal(steps),
      step: (event) => output.onStep(event),
      error: (problem) => {
        failed = true;
        output.showError(problem.message);
        onError?.(problem);
      },
      ...more,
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

// Clear empties the box for the next job; the sheet below stays until the next one (on
// 2026-11-12). It's off while a sheet is being built.
function clearForm() {
  if (outputs.prep.running) return;
  formError($("#prep-form"), "");
  resetPrep(); // prep.js
  $("#prep-posting").focus();
}
panels.prep.querySelector("[data-clear]").addEventListener("click", clearForm);

// ----- Settings -----
// Display (theme, text size) for everyone; account actions when signed
// in (2026-10-30). Changes apply at once and are kept in this
// browser; signed in, also with the account (accounts/settings.py), so devices match.
// display-settings.js applies the browser's copy before the page is first drawn.

// Settings in groups (2026-11-18: "looks primitive", "too empty"), laid out from
// research: related settings grouped under headings (Android's settings guidelines), at most
// about five groups (Microsoft's); a choice of 2 to 5 that applies at once as a segmented
// control, and an on-off one as a switch named for the setting (NN/g's toggle-switch
// guidelines); each with a one-line hint; deleting at the end.
const SETTING_SECTIONS = [
  {
    title: "Appearance",
    rows: [
      {
        name: "theme",
        label: "Theme",
        hint: "Match my device follows its light or dark mode.",
        options: [
          ["system", "Match my device"],
          ["light", "Light"],
          ["dark", "Dark"],
        ],
      },
      {
        name: "text_size",
        label: "Text size",
        hint: "For every page and prep sheet.",
        options: [
          ["normal", "Normal"],
          ["larger", "Larger"],
          ["largest", "Largest"],
        ],
      },
      {
        name: "contrast",
        label: "High contrast",
        hint: "Gray text and borders turn darker, or lighter in dark mode.",
        on: "more",
      },
    ],
  },
  {
    title: "Motion",
    rows: [
      {
        name: "motion",
        label: "Reduce motion",
        hint: "Stops the lens on the dotted bands and smooth scrolling. Already on when your device asks for less motion.",
        on: "reduce",
      },
    ],
  },
  {
    title: "Prep sheets",
    rows: [
      {
        name: "previews",
        label: "Source previews",
        hint: "Pointing at a source number shows the line it backs, before you open it.",
        on: "on",
        off: "off",
      },
      {
        name: "source_links",
        label: "Open sources in a new tab",
        hint: "Keeps your prep sheet open behind them.",
        on: "new_tab",
        off: "same_tab",
      },
      {
        name: "copy_format",
        label: "Copy text as",
        hint: "Markdown keeps headings and bold for notes apps like Notion or Obsidian.",
        options: [
          ["plain", "Plain text"],
          ["markdown", "Markdown"],
        ],
      },
    ],
  },
];
// Every setting's standard value, as accounts/settings.py has them.
const SETTING_DEFAULTS = {
  theme: "system",
  text_size: "normal",
  contrast: "standard",
  motion: "system",
  previews: "on",
  source_links: "new_tab",
  copy_format: "plain",
};
const setting = (name) => readerSettings[name] || SETTING_DEFAULTS[name];
// Font and spacing were choices until 2026-11-18: a browser may still hold them.
const RETIRED_SETTINGS = ["font", "spacing"];
let readerSettings = storedSettings();
let settingsSaveTimer = null;

function storedSettings() {
  try {
    const stored = JSON.parse(localStorage.getItem("firmfinds-settings") || "{}");
    for (const name of RETIRED_SETTINGS) delete stored[name];
    return stored;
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
  applySourceLinks(document);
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
  const sections = SETTING_SECTIONS.map((section) => {
    const card = element("section", "settings-card");
    const heading = element("h2", "settings-heading", section.title);
    heading.id = `settings-${section.title.toLowerCase().replace(/\W+/g, "-")}`;
    card.setAttribute("aria-labelledby", heading.id);
    card.append(heading, ...section.rows.map(settingRow));
    return card;
  });
  $("#settings-display").replaceChildren(...sections);
  showSettingsAccount();
}

// One setting: its name and hint on the left, its control on the right (below on phones).
function settingRow(row) {
  const text = element("div", "setting-text");
  const label = element("span", "setting-label", row.label);
  label.id = `setting-${row.name}-label`;
  const hint = element("p", "setting-hint", row.hint);
  hint.id = `setting-${row.name}-hint`;
  text.append(label, hint);
  if (!row.options) {
    // A switch: the whole row turns it on or off.
    const line = element("label", "setting-row setting-switch");
    const input = element("input", "switch");
    input.type = "checkbox";
    input.setAttribute("role", "switch");
    input.setAttribute("aria-labelledby", label.id);
    input.setAttribute("aria-describedby", hint.id);
    input.checked = setting(row.name) === row.on;
    const off = row.off || SETTING_DEFAULTS[row.name];
    input.addEventListener("change", () => changeSetting(row.name, input.checked ? row.on : off));
    line.append(text, input);
    return line;
  }
  // A segmented control: radio buttons drawn as joined buttons, the chosen one filled.
  const line = element("div", "setting-row");
  const group = element("fieldset", "segmented");
  group.setAttribute("aria-describedby", hint.id);
  group.append(element("legend", "visually-hidden", row.label));
  const chosen = setting(row.name);
  for (const [value, name] of row.options) {
    const option = choice(`setting-${row.name}`, value, name);
    const input = option.querySelector("input");
    input.checked = value === chosen;
    input.addEventListener("change", () => changeSetting(row.name, value));
    group.append(option);
  }
  line.append(text, group);
  return line;
}

// What Settings offers depends on being signed in, which can change while it's open.
function showSettingsAccount() {
  const signedIn = Boolean(accessToken);
  $("#settings-account").hidden = !signedIn;
  $("#settings-guest-note").hidden = signedIn;
}

$("#menu-settings-button").addEventListener("click", (event) => {
  event.preventDefault();
  if (menuDrawer.open) menuDrawer.close();
  if (closeDashboardView() && onSettingsPage) return;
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

$("#settings-delete-packs").addEventListener("click", () => confirmDeleteAllPacks()); // prep.js
$("#settings-download-packs").addEventListener("click", () => downloadAllPacks()); // prep.js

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

// One option of a segmented control (Settings).
function choice(name, value, text) {
  const label = element("label", "segment");
  const input = element("input");
  input.type = "radio";
  input.name = name;
  input.value = value;
  label.append(input, element("span", "", text));
  return label;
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

// Prints only the prep sheet (style.css, "@media print"); browsers name the PDF after the
// page title, so it is "FirmFinds_<Company>_<Role>" while printing ("FirmFinds_Notion.pdf").
function printBrief(company, tab = "prep") {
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

// The two buttons every prep sheet has: its PDF (the browser's own "Save as PDF";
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
      const markdownWanted = setting("copy_format") === "markdown"; // Settings → Copy text as
      await navigator.clipboard.writeText(markdownWanted ? markdown.trim() : briefAsText(markdown));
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
    "citation copy partly-mark source-details source-number sources tag " +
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

// ----- Side panels: the sheet's sections (left) and saved prep sheets (right) -----
// (2026-10-28): on wide screens the sheet's section headings
// sit on the left and the saved prep sheets on the right: a signed-in account's (any
// device), or this browser's for guests. On narrower screens both are in the Menu.

// Which side panels each address has; every other page has none (2026-11-09).
// About and Privacy and Terms have the left one only, as their table of contents (on
// 2026-11-15).
const SIDE_PANELS_AT = {
  "/": "prep",
  "/about": "contents",
  "/legal": "contents",
};
let packOutlineSections = []; // the open prep sheet's headings (prep.js)

// Scrolls to one of the sheet's sections (from the side list, or the menu's list).
function jumpTo(section) {
  section.scrollIntoView({ behavior: scrollMotion(), block: "start" });
  section.tabIndex = -1; // so keyboard users continue reading from that heading
  section.focus({ preventScroll: true });
  // Near the end of a short brief the page can't scroll that section to the top, so
  // the clicked one is marked directly; scrolling by hand takes over from here.
  markedByClickAt = Date.now();
  markCurrentSection(section);
}

// The headings the left panel lists: the open sheet's sections, or, on About and Privacy
// and Terms, the page's headings, big and small alike (like a brief's list).
function outlineSections() {
  if (onHomePage()) {
    if (outputs.prep.result.hidden) return [];
    return packOutlineSections.filter((section) => section.isConnected);
  }
  const page = shownContent();
  return page ? [...page.querySelectorAll(":scope > h2, :scope > h3")] : [];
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
  const title = onHomePage() ? "In this prep sheet" : "On this page";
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

function savedDate(iso) {
  return new Date(iso).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

// "Menu" in the top bar (narrower screens; wide ones show the same beside the page) opens
// a panel (2026-10-30): the open sheet's sections and the saved prep sheets, then
// Settings and About. The saved sheets' list itself moves into the panel while it's open,
// so there is one list, and goes back when the panel closes.
const menuDrawer = $("#menu-drawer");
const savedPacksHome = document.createComment("saved prep sheets go back here");
$("#saved-packs").before(savedPacksHome);

// Too small for the side panels: the page's sections and, on the home page, the saved
// sheets are in the menu.
const sidePanelsHidden = window.matchMedia("(max-width: 939px)");

$("#menu-button").addEventListener("click", () => {
  if (sidePanelsHidden.matches && onHomePage()) $("#packs-drawer-list").append($("#saved-packs"));
  // The sections list on the home page (it says how to fill it) and on text pages; the
  // saved sheets on the home page only, since they open there.
  $("#jump-toggle").closest("section").hidden = !onHomePage() && !outlineSections().length;
  $("#packs-toggle").closest("section").hidden = !onHomePage();
  showJumpList(false);
  showPacksInMenu(false);
  menuDrawer.showModal();
});

function showPacksInMenu(open) {
  $("#packs-toggle").setAttribute("aria-expanded", String(open));
  $("#packs-drawer-list").hidden = !open;
}

$("#packs-toggle").addEventListener("click", () => {
  showPacksInMenu($("#packs-toggle").getAttribute("aria-expanded") !== "true");
});

// The open sheet's sections; choosing one closes the menu and goes there.
function showJumpList(open) {
  const sections = outlineSections();
  $("#jump-toggle").setAttribute("aria-expanded", String(open));
  $("#jump-list").hidden = !open || !sections.length;
  $("#jump-empty").hidden = !open || sections.length > 0;
  $("#jump-list").replaceChildren(...outlineEntries(sections, () => menuDrawer.close()));
}

$("#jump-toggle").addEventListener("click", () => {
  showJumpList($("#jump-toggle").getAttribute("aria-expanded") !== "true");
});
menuDrawer.addEventListener("close", () => savedPacksHome.after($("#saved-packs")));
// A click on the dimmed page beside the panel closes it, as people expect of a side panel.
menuDrawer.addEventListener("click", (event) => {
  if (event.target === menuDrawer) menuDrawer.close();
});

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Settings → Open sources in a new tab: a sheet's outside links open in a new tab, or in
// this one. Applied to each sheet shown, and to an open one when the setting changes.
function applySourceLinks(within) {
  const newTab = setting("source_links") !== "same_tab";
  for (const anchor of within.querySelectorAll('.brief a[href^="http"], #tip a[href^="http"]')) {
    if (newTab) anchor.target = "_blank";
    else anchor.removeAttribute("target");
  }
}

// A link that opens in a new tab; only https addresses become links (saved cards come
// back from storage, so their addresses are checked here too).
function externalLink(url, text) {
  if (!/^https:\/\//i.test(url || "")) return element("span", "", text);
  const anchor = element("a", "", text);
  anchor.href = url;
  if (setting("source_links") !== "same_tab") anchor.target = "_blank";
  anchor.rel = "noopener noreferrer";
  return anchor;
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
let sheetSources = {}; // the open prep sheet's sources by number, for citation previews

const STAGE_TIPS = {
  "Reading the company's website":
    "Reading its homepage and about page, so we research the right company.",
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
  "Finding the right people": "An AI analyst finds the company's leaders and their current titles.",
  "Writing the brief": "An AI writer turns the sourced facts into the brief.",
  "Checking every claim has a source":
    "Removes anything without a source and any number not found in a source.",
  "Fact-checking claims against their sources":
    "An AI fact-checker reads each claim's cited sources and removes claims they don't support.",
  Formatting: "Adding the source list and freshness warnings.",
  "Writing talking points and questions":
    "An AI writes talking points and questions from the posting and the company's checked facts.",
  "Checking them against the sheet's facts":
    "Leaves out any talking point or question whose company claim no cited fact supports.",
  "Reading the company's own pages":
    "Searching only the company's own website for its values and how it hires.",
  "Finding its values and interview steps":
    "An AI picks the values and interview steps, each kept only if its quote is on the page.",
};

function withTip(node, text) {
  node.dataset.tip = text;
  node.tabIndex = 0;
  return node;
}

function citationPreview(target) {
  const source = sheetSources[target.dataset.source];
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

// Settings → Source previews off: a source number is a plain link to its page.
const previewsOff = (target) =>
  target?.classList.contains("citation") && setting("previews") === "off";

function showTip(target) {
  if (previewsOff(target)) return;
  if (target.classList.contains("citation") && sheetSources[target.dataset.source]) {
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
// A sheet's job details (company, role, pay, deadline, link) copy themselves when clicked
//. Runs before the preview handler below (capture), so the preview then shows
// "Copied ✓".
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
  if (previewsOff(target)) return; // the link opens as any link does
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

const FIND_ROOTS = ["main", "#brief-outline", "#saved-packs", ".page-footer"];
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
    window.scrollBy({ top: box.top - window.innerHeight / 3, behavior: scrollMotion() });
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

// The line shows only when it matters: one use left, none, or a problem (2026-11-18:
// fewer words on the home page). It keeps its text while hidden, for when uses change.
function showUses() {
  const line = $("#uses");
  line.classList.toggle("empty", Boolean(uses && uses.left === 0));
  line.hidden = Boolean(uses && !uses.error && uses.left > 1);
  if (!uses) {
    line.textContent = "";
    return;
  }
  if (uses.error) {
    line.textContent = uses.error;
    return;
  }
  if (uses.searching_paused) {
    line.textContent = ""; // uses left this hour don't matter while new sheets are paused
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
  line.replaceChildren(text);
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

// When the month's web searches are used up, the home page says so before anyone tries,
// and its button is off (2026-10-30); saved prep sheets still open.
function showSearchingPaused(paused) {
  const panel = panels.prep.querySelector(".panel");
  panel.querySelector(".searching-paused")?.remove();
  panels.prep.querySelector("button[type=submit]").disabled = paused || outputs.prep.running;
  $("#prep-example").disabled = paused; // "Try an example" would only be refused
  if (!paused) return;
  const note = element("div", "notice searching-paused");
  note.setAttribute("role", "status");
  note.append(
    element(
      "p",
      "",
      "New prep sheets are paused: FirmFinds has used this month's free web searches. They work again when the monthly allowance resets. Your saved prep sheets still open.",
    ),
  );
  panel.prepend(note);
}

// The admin dashboard shows as a view of this page (2026-11-18; it was a full-screen pop-up
// that hid the top bar and menu): under the top bar, opening with the site's dotted band,
// and in the same styles as every page. It has no address of its own, so none gives it
// away (2026-10-30): Back, Close, the logo, Home or any page in the menu leave it.
let dashboardReturn = null; // the page's title and scroll position under the dashboard

function showDashboardView(view) {
  closeDashboardView(false);
  dashboardReturn = { title: document.title, scroll: window.scrollY };
  document.body.classList.add("dashboard-open");
  document.body.dataset.side = ""; // no side lists beside it
  $("#main").append(view);
  history.pushState({ dashboard: true }, "", location.href); // so Back leaves it
  document.title = "Dashboard · FirmFinds";
  window.scrollTo({ top: 0 });
}

// Leaves the dashboard; `goBack` also takes its history entry away (Close, the logo, Home).
function closeDashboardView(goBack = true) {
  const view = $("#dashboard-page");
  if (!view) return false;
  view.remove();
  document.body.classList.remove("dashboard-open");
  if (dashboardReturn) {
    document.title = dashboardReturn.title;
    window.scrollTo({ top: dashboardReturn.scroll });
  }
  dashboardReturn = null;
  showOutline();
  if (goBack && history.state?.dashboard) history.back();
  return true;
}

// The admin dashboard has no page of its own: admins get a Dashboard entry in the menu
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
    if (menuDrawer.open) menuDrawer.close();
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
  if (menuDrawer.open) menuDrawer.close();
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
      if (event === "PASSWORD_RECOVERY") openSignIn("new-password");
      else if (session && !settingNewPassword && signInDialog.open) signInDialog.close();
      const account = session?.user?.id ?? null;
      if (account === signedInAs) return;
      signedInAs = account;
      loadAccountSettings();
      refreshUses();
      // The account's prep sheets when signed in, this browser's when not (prep.js, once
      // it has loaded).
      window.showSavedPacks?.();
    });
    if (fromLink) offerSignInFromLink(fromLink);
  } else {
    showAccount(null);
    refreshUses();
  }
}

setUpAccounts();
showPage();
if (atSignInAddress()) showSignInPopup();
