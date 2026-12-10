// Prep for a job: paste a job already picked, get a cited prep sheet.
// Shown on the home page (home.js moves it there). Loaded after app.js and the scripts
// split from it, whose helpers it uses ($, element, run, outputs, requestJson, …).
//
// One box takes the job's link or the whole posting. Pressing the button
// does up to three things, each only when still needed:
//   1. reads the posting (POST /api/prep/posting): its fields show at once, and the server
//      keeps them under a token;
//   2. finds the company's website, asking which company when the name is shared, and
//      showing a website box only when none is found;
//   3. builds the prep sheet (GET /api/prep, one use), streamed step by step.
// Stopping after 1 or 2 costs no use: the reader answers and presses the button again. A
// website the server finds isn't the company's costs no use either: the website box opens
// to fix it.

const prepForm = $("#prep-form");
const PACKS_KEY = "firmfinds.prepPacks";
const MAX_PACKS = 12; // in a guest's browser; an account keeps 50 (accounts/prep_packs.py)
// "Try an example" fills the box with this link: a real Figma intern posting on Greenhouse.
const EXAMPLE_POSTING = "https://boards.greenhouse.io/figma/jobs/6143238004";
// A link alone in the box: one word that starts like an address. Anything else is the
// posting's text.
const LINK_ONLY = /^(?:https?:\/\/|www\.)\S+$/i;

// { given, token, posting }: the posting read for what the box holds; token is null once the
// server has forgotten it.
let prepRead = null;
let prepCompany = ""; // the company the pack is for: the posting's, or the one chosen
let prepWebsite = ""; // its website, found or typed
let prepFoundBy = ""; // how: "lookup", "search" (its paid search ran) or "typed", for the dashboard

const prepBox = (name) => $(`#prep-${name}`);
const prepGiven = () => prepBox("posting").value.trim();

// The box is one big bar for a link, which grows into a large text area for a posting: text
// that isn't a link and has a line break or no longer fits on one line. Typing a link or a few
// words keeps the bar, so it doesn't jump at the first letter. In the bar, Enter builds, as in
// any one-line box; in a pasted posting it starts a line.
function sizePrepBox() {
  const given = prepGiven();
  const bar = prepBox("bar");
  const box = prepBox("posting");
  bar.classList.remove("posting"); // measured as the bar, where the text stays on one line
  if (given === "" || LINK_ONLY.test(given)) return;
  bar.classList.toggle("posting", given.includes("\n") || box.scrollWidth > box.clientWidth);
}
prepBox("posting").addEventListener("input", sizePrepBox);
prepBox("posting").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || prepBox("bar").matches(".posting")) return;
  event.preventDefault();
  prepForm.requestSubmit();
});

// What to send for the box: a link, or the posting's text.
function prepSent() {
  const given = prepGiven();
  if (!LINK_ONLY.test(given)) return { link: "", text: given };
  return {
    link: given.replace(/^http:\/\//i, "https://").replace(/^www\./i, "https://www."),
    text: "",
  };
}

function setPrepLookup(text, tone = "", choices = [], onChoose = () => {}) {
  const box = prepBox("lookup");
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

function showPrepWebsiteBox(shown) {
  prepBox("website-field").hidden = !shown;
  if (!shown) prepBox("website").value = "";
}

// The fields the posting states, shown as soon as it's read, while the pack is built. The
// ones it doesn't state are named once, not one row each.
function showPrepJob(posting) {
  const rows = [
    ["Company", posting.company],
    ["Role", posting.role],
    ["Team", posting.team],
    ["Skills", posting.skills.join(", ")],
    ["Pay", posting.pay],
    ["Location", posting.location],
    ["Deadline", posting.deadline],
  ];
  const list = element("ul", "prep-job-fields");
  for (const [label, value] of rows.filter(([, value]) => value)) {
    const row = element("li");
    row.append(element("strong", "", `${label}: `), value);
    list.append(row);
  }
  const card = prepBox("job");
  card.replaceChildren(element("p", "", `Read from ${posting.read_from}:`), list);
  const missing = rows.filter(([, value]) => !value).map(([label]) => label.toLowerCase());
  if (missing.length)
    card.append(element("p", "missing", `The posting doesn't say: ${missing.join(", ")}.`));
  card.hidden = false;
}

function usePrepCompany(match) {
  prepCompany = match.company;
  prepWebsite = match.website;
}

// The server opened the website and the company's name wasn't on it (a website named by
// the posting's page would otherwise leave no box to correct it). The box opens with
// that website, to correct it, or to clear it so the company's site is looked up. The
// message goes right under the box, not below the landing where a run's errors go: the
// reader is looking at the box, and nothing ran.
function askForWebsite(problem) {
  const box = prepBox("website");
  showPrepWebsiteBox(true);
  box.value = prepWebsite;
  prepWebsite = "";
  setPrepLookup(problem.message, "warn");
  box.setAttribute("aria-invalid", "true");
  box.setAttribute("aria-describedby", prepBox("lookup").id);
  outputs.prep.status.hidden = true;
  outputs.prep.error.hidden = true;
  // Focus alone scrolls only far enough to show the box, and with a long pasted posting the
  // message under it stayed below the screen's edge: both are brought into view.
  box.focus({ preventScroll: true });
  if (!onScreen(box) || !onScreen(prepBox("lookup"))) {
    prepBox("lookup").scrollIntoView({ block: "center", behavior: scrollMotion() });
  }
}

// Whether all of an element is on screen, below the fixed top bar.
function onScreen(node) {
  const { top, bottom } = node.getBoundingClientRect();
  return top >= $(".top-bar").getBoundingClientRect().bottom && bottom <= window.innerHeight;
}

// Finds the company's website. Returns false when the reader has to choose or type:
// several companies share the name, the name looks misspelled, or no site was found.
async function findPrepWebsite(company) {
  setPrepLookup("Finding the company's website…", "busy");
  let body;
  try {
    body = await requestJson(`/api/website?${new URLSearchParams({ company })}`);
  } catch (error) {
    setPrepLookup(problemText(error), "warn");
    return false;
  }
  const matches = body.matches || [];
  const suggestions = body.did_you_mean || [];
  prepFoundBy = body.searched ? "search" : "lookup"; // the server knows a listed site itself
  const again = " Then press Build prep sheet again.";
  const choose = (match, shown) => {
    usePrepCompany(match);
    setPrepLookup(`✓ Using ${shown}.${again}`, "ok");
    prepBox("button").focus();
  };
  if (matches.length === 1) {
    usePrepCompany({ company, website: matches[0].website });
    setPrepLookup(`✓ Found ${matches[0].website}.`, "ok");
    return true;
  }
  if (matches.length > 1) {
    setPrepLookup(`Several companies are called “${company}”. Which one?`, "ask", matches, (m) =>
      choose({ company, website: m.website }, m.website),
    );
  } else if (suggestions.length) {
    setPrepLookup(`We couldn't find “${company}”. Did you mean:`, "ask", suggestions, (m) =>
      choose(m, `${m.company} · ${m.website}`),
    );
  } else {
    setPrepLookup(noWebsiteFound(company) + again, "warn");
    showPrepWebsiteBox(true);
    prepBox("website").focus();
  }
  return false;
}

async function readPrepPosting() {
  const given = prepGiven();
  // Read again because the server forgot it: the company and website chosen for it, and
  // a website typed for it, still apply.
  const again = prepRead?.given === given;
  setPrepLookup("Reading the posting…", "busy");
  try {
    const read = await requestJson("/api/prep/posting", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(prepSent()),
    });
    prepRead = { given, token: read.token, posting: read.posting };
    setPrepLookup("");
    if (again) return true;
    prepCompany = read.posting.company || "";
    prepWebsite = read.website ? read.website.replace(/^https:\/\//, "") : "";
    prepFoundBy = ""; // the posting named it, or the lookup will say
    showPrepWebsiteBox(false);
    showPrepJob(read.posting);
    return true;
  } catch (error) {
    setPrepLookup("");
    formError(prepForm, problemText(error), prepBox("posting"));
    return false;
  }
}

prepForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  // Enter in the box while this page works: its button already says "Working…". A message
  // here would share the server's BUSY (a sheet built on another device), which must stay.
  if (outputs.prep.running) return;
  if (!prepGiven()) {
    formError(prepForm, NOTHING_GIVEN, prepBox("posting"));
    prepBox("posting").focus();
    return;
  }
  formError(prepForm, "");
  // Busy for the whole press: reading the posting and finding the website take seconds,
  // and a second press then started a second run, refused as one already running.
  outputs.prep.setBusy(true);
  try {
    await buildPrepSheet();
  } finally {
    outputs.prep.setBusy(false);
  }
});

async function buildPrepSheet() {
  const unread = prepRead?.given !== prepGiven() || !prepRead.token;
  if (unread && !(await readPrepPosting())) return;
  if (!prepCompany) {
    formError(prepForm, NO_COMPANY_NAMED, prepBox("posting"));
    prepBox("posting").focus();
    return;
  }
  const typed = prepBox("website").value.trim();
  if (typed) {
    prepWebsite = typed;
    prepFoundBy = "typed";
  }
  if (!prepWebsite && !(await findPrepWebsite(prepCompany))) return;
  const params = new URLSearchParams({
    posting: prepRead.token,
    company: prepCompany,
    website: prepWebsite,
    found_by: prepFoundBy,
    // Minutes ahead of UTC, so the sheet is dated by the visitor's clock, not the server's.
    utc_offset: -new Date().getTimezoneOffset(),
  });
  const role = prepRead.posting.role;
  const title = `Preparing for ${role ? `${role} at ${prepCompany}` : prepCompany}`;
  let started = null; // this run's token, once the server has given one
  await run(outputs.prep, prepForm, { url: `/api/prep?${params}` }, title, PREP_DONE, {
    run: ({ token }) => {
      started = token;
      localStorage.setItem(RUN_KEY, JSON.stringify({ token, title, at: Date.now() }));
    },
    pack: (pack) => showPack(pack),
    error: (problem) => problem.field === "website" && askForWebsite(problem),
    // Gone (410): the server no longer has the posting (it restarted, or an hour passed),
    // so the next press reads it again.
    refused: (refusal) => refusal.status === 410 && (prepRead.token = null),
  });
  forgetRun(started); // it arrived, failed, or can't be fetched anymore
}

// Forgets the sheet this browser remembers as being built, only if it is this page's run:
// a press refused here may end while another tab's sheet is still being built.
// Regression: a guest's second tab, refused, forgot the first tab's sheet, which a reload
// then lost though its use was spent.
function forgetRun(token) {
  let left = null;
  try {
    left = JSON.parse(localStorage.getItem(RUN_KEY));
  } catch {
    return; // unreadable: the next page load forgets it
  }
  if (token && left?.token === token) localStorage.removeItem(RUN_KEY);
}

const PREP_DONE = "Your prep sheet is ready";

// A sheet still being built when this page was reloaded, or left and opened again: shown
// once it's ready, without spending another use. Only once the page knows who is signed
// in, so a guest's sheet is kept in the browser and an account's isn't. Only a page that
// shows Prep for a job picks it up: About or Privacy would file it away unseen and forget
// it, so the home page the visitor comes back to would show nothing.
async function resumeLeftRun() {
  if (!$("#home-prep")) return;
  let left = null;
  try {
    left = JSON.parse(localStorage.getItem(RUN_KEY));
  } catch {
    // unreadable: nothing to pick up
  }
  if (!left?.token || !(Date.now() - left.at < RUN_CHECK_FOR_MS)) {
    localStorage.removeItem(RUN_KEY);
    return;
  }
  await run(outputs.prep, prepForm, { token: left.token }, left.title, PREP_DONE, {
    pack: (pack) => showPack(pack),
  });
  forgetRun(left.token);
}

prepBox("website").addEventListener("input", () => {
  setPrepLookup("");
  prepBox("website").removeAttribute("aria-invalid");
  prepBox("website").removeAttribute("aria-describedby");
});

prepBox("example").addEventListener("click", () => {
  resetPrep();
  prepBox("posting").value = EXAMPLE_POSTING;
  sizePrepBox();
  prepBox("button").focus();
});

// Clear (app.js, clearForm) empties the box; this forgets what was read for it.
function resetPrep() {
  prepForm.reset();
  sizePrepBox();
  prepRead = null;
  prepCompany = "";
  prepWebsite = "";
  prepFoundBy = "";
  setPrepLookup("");
  showPrepWebsiteBox(false);
  prepBox("job").hidden = true;
}

// ----- A prep sheet on the page ("pack" in the code) -----

// `saved` is set when a sheet is reopened: { savedAt }. A new sheet is kept in this
// browser for a guest; an account's was saved by the server before it was sent, and one
// begun as a guest by someone who has signed in since is claimed for the account.
function showPack(pack, saved = null) {
  packTitle = pack.title;
  sheetSources = pack.sources || {};
  const result = outputs.prep.freshResult();
  if (saved) {
    // A sheet still being built keeps its progress in view.
    if (!outputs.prep.running) {
      outputs.prep.status.hidden = true;
      outputs.prep.error.hidden = true;
    }
    const when = savedDate(saved.savedAt);
    result.append(
      element("p", "notice", `Saved prep sheet from ${when}. Build it again for the latest.`),
    );
  } else if (accessToken && pack.claim) {
    claimPack(pack.claim, result);
  } else {
    if (!accessToken) keepPackInBrowser(pack);
    showSavedPacks();
  }
  // The main button last, on the right, as in the job bar and the confirm screens.
  const toolbar = element("div", "toolbar");
  toolbar.append(
    copyTextButton(pack.markdown),
    downloadButton(`${pack.company}_${pack.role || "prep"}`),
  );
  const body = element("div", "brief prep-pack");
  body.append(cleanBrief(pack.html));
  applySourceLinks(body);
  showBackupNote(body);
  addPracticeButton(body, pack); // practice.js
  result.append(toolbar, body);
  packOutlineSections = [...body.querySelectorAll(":scope > h2")];
  showOutline();
}

// ----- Where sheets are kept: the account, or this browser -----

function packsInBrowser() {
  try {
    return JSON.parse(localStorage.getItem(PACKS_KEY)) || [];
  } catch {
    return []; // storage blocked (private window) or unreadable: nothing saved
  }
}

// Newest first, as the account's list is ordered.
const packOrder = (a, b) => new Date(b.savedAt) - new Date(a.savedAt);

function storePacksInBrowser(packs) {
  // The newest MAX_PACKS. A full browser storage drops the last ones until the rest fit.
  for (let kept = [...packs].sort(packOrder).slice(0, MAX_PACKS); ; kept = kept.slice(0, -1)) {
    try {
      if (kept.length) localStorage.setItem(PACKS_KEY, JSON.stringify(kept));
      else localStorage.removeItem(PACKS_KEY);
      return;
    } catch {
      if (!kept.length) return; // blocked: nothing can be kept
    }
  }
}

// One sheet per job: its link, else its company and role. (An account's sheets are kept
// by the link without its tracking parts: accounts/prep_packs.py, job_key.)
function packKey(pack) {
  return (pack.posting?.link || `${pack.company}|${pack.role}`).toLowerCase();
}

function keepPackInBrowser(pack) {
  const key = packKey(pack);
  const kept = { ...pack, key, savedAt: new Date().toISOString() };
  delete kept.claim; // of use only in the next few minutes, and only to this page
  storePacksInBrowser([kept, ...packsInBrowser().filter((old) => old.key !== key)]);
}

// Signed in while the sheet was being built: the run began as a guest's, so the server
// held the sheet for a few minutes instead of saving it, and it's saved to the account
// now. A sheet that can't be saved says so above it, while it's still on screen to copy
// or download.
async function claimPack(claim, result) {
  try {
    await requestJson("/api/prep-packs/claim", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ claim }),
    });
  } catch {
    // Held, gone or unreachable, the way to keep it is the same: the sheet is on screen.
    const problem = element("p", "notice", CLAIM_FAILED);
    problem.setAttribute("role", "alert");
    result.prepend(problem);
  }
  showSavedPacks();
}

const browserPacks = {
  // Safari deletes a site's stored data after 7 days of use without a visit to it.
  where:
    `This browser keeps your newest ${MAX_PACKS}; Safari clears them after 7 days without a ` +
    "visit. Sheets you build while signed in are kept on any device. Opening one is free.",
  list: async () =>
    packsInBrowser()
      .sort(packOrder)
      .map(({ key, company, role, savedAt }) => ({ key, company, role, savedAt })),
  open: async (item) => packsInBrowser().find((pack) => pack.key === item.key),
  texts: async () =>
    packsInBrowser()
      .sort(packOrder)
      .map((pack) => pack.markdown?.trim())
      .filter(Boolean),
  remove: async (item) =>
    storePacksInBrowser(packsInBrowser().filter((pack) => pack.key !== item.key)),
  removeAll: async () => storePacksInBrowser([]),
};

const accountPacks = {
  where: "Saved to your account, on any device. Opening one is free.",
  list: async () =>
    (await requestJson("/api/prep-packs")).packs.map((pack) => ({
      key: pack.id,
      company: pack.company,
      role: pack.role,
      savedAt: pack.saved_at,
    })),
  open: (item) => requestJson(`/api/prep-packs/${item.key}`),
  // All in one request: one request per sheet would run into the 30-a-minute limit.
  texts: async () =>
    (await requestJson("/api/prep-packs/download")).texts.map((text) => text.trim()),
  remove: (item) => requestJson(`/api/prep-packs/${item.key}`, { method: "DELETE" }),
  removeAll: () => requestJson("/api/prep-packs", { method: "DELETE" }),
};

const savedPacks = () => (accessToken ? accountPacks : browserPacks);

// Settings → Download all: every saved sheet in one Markdown file, newest first.
async function downloadAllPacks() {
  const store = savedPacks();
  const button = $("#settings-download-packs");
  button.disabled = true;
  try {
    const sheets = await store.texts();
    if (!sheets.length) {
      settingsStatus("There are no prep sheets to download yet.");
      return;
    }
    const file = new Blob([sheets.join("\n\n---\n\n") + "\n"], { type: "text/markdown" });
    const link = element("a");
    link.href = URL.createObjectURL(file);
    link.download = "FirmFinds_prep_sheets.md";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000); // after the browser has it
    settingsStatus(`Downloaded ${sheets.length} prep sheet${sheets.length === 1 ? "" : "s"}.`);
  } catch (error) {
    settingsStatus(problemText(error));
  } finally {
    button.disabled = false;
  }
}
let savedPacksRequest = 0;

async function showSavedPacks() {
  const place = savedPacks();
  const request = ++savedPacksRequest;
  const empty = $("#saved-packs-empty");
  $("#saved-packs-where").textContent = place.where;
  let items;
  try {
    items = await place.list();
  } catch (error) {
    if (request === savedPacksRequest) {
      empty.textContent = problemText(error);
      empty.hidden = false;
    }
    return;
  }
  if (request !== savedPacksRequest) return; // signed in or out meanwhile: a newer list is coming
  empty.textContent = "Prep sheets you build appear here.";
  empty.hidden = items.length > 0;
  $("#saved-packs-where").hidden = items.length === 0;
  $("#saved-packs-delete-all").hidden = items.length < 2;
  $("#saved-packs-list").replaceChildren(...items.map((item) => savedPackItem(place, item)));
}

function savedPackItem(place, item) {
  const row = element("li");
  const name = item.role ? `${item.role} · ${item.company}` : item.company;
  const open = element("button", "link-button", name);
  open.type = "button";
  open.append(element("span", "when", savedDate(item.savedAt)));
  open.addEventListener("click", async () => {
    try {
      const pack = await place.open(item);
      if (!pack) throw new Error(PACK_NOT_FOUND);
      // The Menu closes, as it does for a section, so the sheet isn't hidden behind it.
      menuDrawer.close();
      showPack(pack, { savedAt: item.savedAt });
      // To the sheet's top, not the page's: the job box sits above it.
      outputs.prep.scrollToResult();
    } catch (error) {
      $("#saved-packs-empty").textContent = problemText(error);
      $("#saved-packs-empty").hidden = false;
    }
  });
  const forget = element("button", "link-button forget", "×");
  forget.type = "button";
  forget.setAttribute("aria-label", `Delete the prep sheet for ${name}`);
  forget.addEventListener("click", async () => {
    forget.disabled = true;
    try {
      await place.remove(item);
    } finally {
      showSavedPacks();
    }
  });
  row.append(open, forget);
  return row;
}

// From the list's Delete all and from Settings. An account's company research goes with
// its sheets (DELETE /api/prep-packs).
function confirmDeleteAllPacks() {
  confirmScreen({
    title: "Delete all your prep sheets?",
    message: accessToken
      ? "Every prep sheet saved to your account will be deleted, on all your devices, with the company research kept to build them. This can't be undone."
      : "Every prep sheet saved in this browser will be deleted. This can't be undone.",
    confirmLabel: "Delete all prep sheets",
    action: async () => {
      try {
        await savedPacks().removeAll();
      } finally {
        showSavedPacks();
      }
    },
  });
}

$("#saved-packs-delete-all").addEventListener("click", confirmDeleteAllPacks);

showSavedPacks();
accountKnown.then(resumeLeftRun);
