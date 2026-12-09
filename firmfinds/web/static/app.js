// FirmFinds: paste a job, get a cited prep sheet, with live progress (prep.js), plus the
// pages around it: About, Privacy and Terms, Settings, and signing in.
// The server streams events (plan, step, pack, error, done); see web/runs.py.
//
// The page's scripts share one scope and load in this order (index.html): app.js (the
// page's addresses, talking to the server, a run's progress, forms, small helpers),
// settings.js, sheet.js (a sheet's tools), menu.js (the side lists and the Menu), hover.js
// (hover previews), find.js (Find on this page), accounts.js (signing in and uses left; it
// starts the page), then prep.js, practice.js, home.js and band.js. A script may call any
// other's functions once the page has loaded, but while it loads only earlier scripts'.

const $ = (selector) => document.querySelector(selector);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// ----- Pages -----
// The home page (/), About and Privacy and Terms come from the server with their content
// in the page (#page-content); Settings is drawn here; the sign-in pop-up's two addresses
// open over the home page.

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
  // page again would lose a prep sheet still being built, and a guest's use with it.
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
// reach the top bar, where they stay, so the home page's headline doesn't sit level
// with the saved sheets beside it.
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
    menuDrawer.close();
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

// ----- Messages -----
// What the page itself says when something can't be done: what happened, then what to do.
// The server's messages, which the page shows as they come, are in firmfinds/messages.py;
// those both sides say read the same there and here. Errors that mean the same to the
// visitor share one message.

// Reaching the server and running a sheet. ASLEEP is for an answer that isn't the server's
// own (Render's while it wakes), whatever was asked; OFFLINE for no answer at all.
const ASLEEP =
  "Couldn't reach FirmFinds. It may be waking up, which takes about a minute. Please try again soon.";
const OFFLINE = "Couldn't reach FirmFinds. Check your connection, then try again.";
// What to show for a failed request: its own words, or OFFLINE when nothing came back.
// fetch then fails with a TypeError, whose text differs by browser ("Failed to fetch");
// Supabase's sign-in passes that text on with status 0.
const problemText = (error) =>
  error instanceof TypeError || error.status === 0 ? OFFLINE : error.message;
// A run's stream that ended before its first event, the run's token (web/runs.py).
const CUT_OFF = "The connection to FirmFinds dropped as this began. Please try again in a minute.";
// The server's RUN_GONE: a run's outcome asked for after the stream dropped, no longer held.
const RUN_GONE =
  "This prep sheet can't be fetched anymore. If you were signed in, look for it in Your prep sheets; if it isn't there, please build it again.";
// As the server's BUSY, which says it when the sheet runs in another tab.
const STILL_RUNNING =
  "Your prep sheet is still running. Please wait for it to finish, then try again.";
// Shown on the home page before anyone tries; the server's refusal says the same.
const AI_PAUSED =
  "New prep sheets are paused: the AI that writes them isn't answering. Please try again in 10 minutes.";
const SEARCHING_PAUSED =
  "New prep sheets are paused: FirmFinds has used this month's free web searches. They work again when the monthly allowance resets.";

// The job box
const NOTHING_GIVEN = "Paste the job's link or the whole posting.";
const NO_COMPANY_NAMED =
  "The posting doesn't name the company. Paste the whole posting, with the company's name.";
const noWebsiteFound = (company) => `Couldn't find a website for “${company}”. Please enter it.`;

// Saved prep sheets, Settings and the account
const PACK_NOT_FOUND =
  "That prep sheet isn't saved anymore. It may have been removed on another device.";
const CLAIM_FAILED =
  "This prep sheet couldn't be saved to your account. Copy or download it to keep it.";
const typeToConfirm = (phrase) => `Please type "${phrase}" to confirm.`;

// Signing in. An email link works once and for a short time; some mail apps open it first:
// any link that doesn't sign in gets LINK_FAILED.
const ACCOUNTS_OFF =
  "Accounts aren't available right now. You can keep using FirmFinds without one.";
const NO_EMAIL = "Enter your email in the box above first, then try again.";
const PASSWORD_TOO_SHORT = "Enter a password of at least 8 characters.";
const NO_PASSWORD = "Enter your password, or use “Forgot password?”.";
const PASSWORDS_DIFFER = "The two passwords don't match. Please type them again.";
const LINK_FAILED =
  "That link has expired or was already used. Enter your email and press Forgot password? " +
  "to get a new one, or sign in with your password.";

// Practice, copying and speaking
const ANSWER_TOO_SHORT = "Write a little more first: a sentence or two.";
const COPY_FAILED = "Couldn't copy: select the text and copy it instead.";
const MIC_BLOCKED =
  "The microphone is blocked. Allow it from your browser's address bar, or type your answer.";
const NOT_HEARD = "Couldn't hear that. Try again, or type your answer.";

// ----- Talking to the server -----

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
      // Only now: scrolling while the checklist is open aims at where the sheet is before
      // it folds, about 700 px too far.
      if (!this.result.hidden) this.scrollToResult();
    } else {
      this.title.textContent = title;
    }
  }

  // `at`: when it happened (a page that lost the stream shows the steps it missed late).
  onStep({ phase, stage, failed }, at = Date.now()) {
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
        startedAt: at,
        endedAt: null,
      });
      this.announcer.textContent = stage;
    }
    const entry = this.stages.get(stage);
    if (phase === "start") entry.started += 1;
    else entry.finished += 1;
    if (phase !== "start" && entry.finished >= entry.started) entry.endedAt = at;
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

  // Disables the form's buttons (its own, Clear, an example) while the press works.
  setBusy(busy) {
    this.running = busy;
    const button = panels[this.name].querySelector("button[type=submit]");
    button.dataset.label ||= button.textContent;
    for (const other of panels[this.name].querySelectorAll("form button")) other.disabled = busy;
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

// The key under which this browser remembers a prep sheet being built: { token, title, at }
// (prep.js). A page reloaded, or opened again, while it's built shows it once it's ready.
const RUN_KEY = "firmfinds.run";
// How often a page that lost its run's stream asks for the outcome, and for how long: the
// server holds it 10 minutes after the run ends, and a run takes at most a few.
const RUN_CHECK_MS = 3000;
const RUN_CHECK_FOR_MS = 15 * 60 * 1000;

// A run's outcome by its token, once it has one: { pack } or { error }, or null when the
// server no longer holds it (GET /api/prep/run/…, RunResults in web/runs.py). Each answer
// also gives the run's steps so far, to `onProgress`. No answer (a phone waking up, the
// server asleep) is asked again.
async function runOutcome(token, onProgress) {
  const until = Date.now() + RUN_CHECK_FOR_MS;
  while (Date.now() < until) {
    try {
      const answer = await fetch(`/api/prep/run/${encodeURIComponent(token)}`, {
        headers: signedInHeaders(),
      });
      if (answer.status === 410) return null;
      if (answer.status === 200 || answer.status === 202) {
        const body = await answer.json();
        onProgress(body.events || []);
        if (answer.status === 200) return body;
      }
    } catch {
      // not reachable just now: ask again
    }
    await new Promise((done) => setTimeout(done, RUN_CHECK_MS));
  }
  return null;
}

// Runs a prep sheet at `source.url`, streaming its progress, or picks up the run whose
// token is `source.token` (a page reloaded while it was built). Either way a dropped
// stream doesn't lose the sheet: the run goes on at the server, and its outcome is asked
// for with the token the stream began with.
async function run(output, form, source, title, doneTitle, handlers) {
  formError(form, "");
  output.setBusy(true);
  output.start(title);
  let finished = false;
  let failed = false;
  let token = source.token ?? null;
  // `handlers.error`, if given, runs after the error is shown, with all the server sent;
  // `handlers.refused`, after a refusal before the run began is shown, with that refusal;
  // `handlers.run`, with the run's token as soon as it has one.
  const { error: onError, refused: onRefused, run: onRun, pack: onPack, ...more } = handlers;
  const fail = (problem) => {
    failed = true;
    output.showError(problem.message);
    onError?.(problem);
  };
  // Finished once the sheet is here, even if the stream drops before its "done".
  const deliver = (pack) => {
    finished = true;
    onPack?.(pack);
  };
  // The steps shown so far, and those the server says the run has had: a page that lost
  // the stream shows the ones it missed, at the times they happened.
  let shown = 0;
  const catchUp = (events) => {
    if (!shown && events.length && source.token) output.started = Date.now() - events[0].ago * 1000;
    for (const { kind, data, ago } of events.slice(shown)) {
      if (kind === "plan") output.setTotal(data.steps);
      else output.onStep(data, Date.now() - ago * 1000);
    }
    shown = Math.max(shown, events.length);
  };
  try {
    if (source.url) {
      try {
        await streamRun(source.url, {
          run: (started) => {
            token = started.token;
            onRun?.(started);
          },
          plan: ({ steps }) => {
            shown += 1;
            output.setTotal(steps);
          },
          step: (event) => {
            shown += 1;
            output.onStep(event);
          },
          error: fail,
          pack: deliver,
          ...more,
          done: () => (finished = true),
        });
      } catch (error) {
        if (!token) throw error; // refused, or unreachable, before the run began
      }
    }
    if (!finished && !failed) {
      const outcome = token ? await runOutcome(token, catchUp) : null;
      if (outcome?.pack) deliver(outcome.pack);
      else fail(outcome?.error ?? { message: token ? RUN_GONE : CUT_OFF });
    }
    output.stop(failed ? "Couldn't finish" : doneTitle, !failed);
  } catch (error) {
    output.stop("Stopped");
    output.status.hidden = true;
    // An error with a status is the server's own message; without one, the browser's own
    // wording ("NetworkError…") would mean nothing to a reader. It comes back before the
    // run starts, so it shows next to the form.
    formError(form, error.status ? error.message : OFFLINE);
    if (error.status) onRefused?.(error);
  } finally {
    output.setBusy(false);
    refreshUses();
  }
}

// Clear empties the box for the next job; the sheet below stays until the next one.
// It's off while a sheet is being built.
function clearForm() {
  if (outputs.prep.running) return;
  formError($("#prep-form"), "");
  resetPrep(); // prep.js
  $("#prep-posting").focus();
}
panels.prep.querySelector("[data-clear]").addEventListener("click", clearForm);
