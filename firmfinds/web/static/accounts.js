// Signing in, the uses left, and the dashboard for admins. The last of app.js's
// companions to load, it starts the page (see app.js's top for the order).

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

// The line shows only when it matters: one use left, none, or a problem. It keeps its
// text while hidden, for when uses change.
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
  if (pausedBecause()) {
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

async function refreshUses() {
  try {
    uses = await requestJson("/api/limits");
  } catch (error) {
    uses = { error: problemText(error) };
  }
  showUses();
  showSignInUses();
  showDashboardButton();
  showPaused(pausedBecause());
  // Keep "in N min" current, and fetch again when the next use comes back. A refused or
  // failed check is tried again in 30 seconds, or Dashboard would stay hidden until the
  // next sign-in; so is a pause, or the button would stay off after it ends.
  clearInterval(usesTimer);
  if (uses.error || pausedBecause()) {
    usesTimer = setInterval(refreshUses, 30000);
  } else if (uses.next_back_at) {
    usesTimer = setInterval(() => {
      if (Date.now() >= new Date(uses.next_back_at)) refreshUses();
      else showUses();
    }, 30000);
  }
}

// Why new prep sheets are paused, or "": the month's web searches are used up, or the AI
// isn't answering (ai/health.py).
function pausedBecause() {
  if (uses?.searching_paused) return SEARCHING_PAUSED;
  if (uses?.ai_paused) return AI_PAUSED;
  return "";
}

// While new sheets are paused, the home page says so before anyone tries, and its button
// is off; saved prep sheets still open.
function showPaused(reason) {
  const panel = panels.prep.querySelector(".panel");
  panel.querySelector(".searching-paused")?.remove();
  const paused = Boolean(reason);
  panels.prep.querySelector("button[type=submit]").disabled = paused || outputs.prep.running;
  $("#prep-example").disabled = paused || outputs.prep.running; // it would only be refused
  if (!paused) return;
  const note = element("div", "notice searching-paused");
  note.setAttribute("role", "status");
  note.append(element("p", "", `${reason} Your saved prep sheets still open.`));
  panel.prepend(note);
}

// The admin dashboard shows as a view of this page, not a pop-up that hides the top bar
// and menu: under the top bar, opening with the site's dotted band,
// and in the same styles as every page. It has no address of its own, so none gives it
// away: Back, Close, the logo, Home or any page in the menu leave it.
let dashboardReturn = null; // the page's title and scroll position under the dashboard

function showDashboardView(view) {
  closeDashboardView(false);
  dashboardReturn = { title: document.title, scroll: window.scrollY };
  document.body.classList.add("dashboard-open");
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

// The admin dashboard has no page of its own: admins get a Dashboard entry in the menu,
// which the server's "admin" field turns on for them only, and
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
    menuDrawer.close();
    const { openDashboard } = await import("/static/dashboard.js");
    openDashboard();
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
// (its own screen with only an email box), or setting a new password.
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
  menuDrawer.close();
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

// Says so in the dialog, and returns true, when the sign-in service didn't load.
function accountsUnavailable() {
  if (auth) return false;
  signInMessage(ACCOUNTS_OFF, true);
  return true;
}

// Runs a Supabase sign-in call, showing its error in the dialog, or `done` on success
// (without `done`, success closes the dialog). Says whether it succeeded.
async function tryAuth(call, done) {
  if (accountsUnavailable()) return false;
  signInMessage("Working…");
  const { error } = await call();
  if (error) {
    signInMessage(problemText(error), true);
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
    signInMessage(NO_EMAIL, true);
    input.setAttribute("aria-invalid", "true"); // outlines the box that needs filling
    input.addEventListener("input", () => input.removeAttribute("aria-invalid"), { once: true });
    input.focus();
  }
  return email;
}

function passwordEntered(input) {
  const password = input.value;
  if (password.length < 8) {
    signInMessage(PASSWORD_TOO_SHORT, true);
    input.focus();
    return null;
  }
  return password;
}

const backHere = () => ({ emailRedirectTo: location.origin });

$("#sign-in-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const email = emailEntered();
  if (!email) return;
  const password = $("#sign-in-password").value;
  if (!password) {
    signInMessage(NO_PASSWORD, true);
    $("#sign-in-password").focus();
    return;
  }
  tryAuth(() => auth.auth.signInWithPassword({ email, password }));
});

const CHECK_EMAIL_TO_CONFIRM =
  "Check your email and click the link to confirm your account. No email? You may " +
  "already have an account: sign in, or use “Forgot password?”.";

$("#sign-up-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const email = emailEntered($("#sign-up-email"));
  const password = email && passwordEntered($("#sign-up-password"));
  if (!password) return;
  if ($("#sign-up-confirm").value !== password) {
    signInMessage(PASSWORDS_DIFFER, true);
    $("#sign-up-confirm").focus();
    return;
  }
  if (accountsUnavailable()) return;
  signInMessage("Working…");
  const { data, error } = await auth.auth.signUp({ email, password, options: backHere() });
  if (error) signInMessage(problemText(error), true);
  else if (data.session)
    signInDialog.close(); // signed in straight away
  // Supabase answers an email that already has an account the same way, sending nothing.
  else signInMessage(CHECK_EMAIL_TO_CONFIRM);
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

// Once saved, the screen closes by itself and a note says so.
$("#new-password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const password = passwordEntered($("#new-password"));
  if (!password) return;
  // Typed twice, like Create account, so a typo can't lock anyone out.
  if ($("#new-password-confirm").value !== password) {
    signInMessage(PASSWORDS_DIFFER, true);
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

// A sign-in that arrives in the page's address, as email links do. The page asks first,
// naming the account: accepting any it found would let a link made from someone else's
// account sign the visitor in to it silently, and what they researched next would be saved
// where the link's sender could read it.
function signInFromAddress() {
  const sent = new URLSearchParams(location.hash.slice(1));
  const [access_token, refresh_token] = [sent.get("access_token"), sent.get("refresh_token")];
  const failed = Boolean(sent.get("error_code") || sent.get("error_description"));
  if (!failed && !(access_token && refresh_token)) return null;
  history.replaceState({}, "", location.pathname + location.search); // out of the address
  return { failed, access_token, refresh_token, newPassword: sent.get("type") === "recovery" };
}

const NEW_PASSWORD_INTRO = $("#new-password-intro").textContent;
let passwordResetFromLink = null; // the link's sign-in, used only when a new password is saved

function linkFailed() {
  openSignIn();
  signInMessage(LINK_FAILED, true);
}

async function offerSignInFromLink({ failed, access_token, refresh_token, newPassword }) {
  if (failed) return linkFailed();
  const signIn = async () => {
    const { error } = await auth.auth.setSession({ access_token, refresh_token });
    if (error) throw new Error(LINK_FAILED);
  };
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

// Settles once the page knows who is signed in, or that no one can be (prep.js waits on it).
let knowAccount;
const accountKnown = new Promise((done) => (knowAccount = done));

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
    let signedInAs; // whose settings, uses, and prep sheets are showing (undefined: nobody's yet)
    auth.auth.onAuthStateChange((event, session) => {
      // Fires on page load (twice), sign-in, sign-out, each token refresh, and each time
      // the tab comes back into view. Only a different account reloads what's shown:
      // reloading on every repeat asks for "uses left" so often it's refused, hiding Dashboard.
      accessToken = session?.access_token ?? null;
      showAccount(session);
      showSettingsAccount();
      if (session && !settingNewPassword && signInDialog.open) signInDialog.close();
      const account = session?.user?.id ?? null;
      knowAccount();
      if (account === signedInAs) return;
      if (signedInAs) {
        localStorage.removeItem(RUN_KEY); // the account's sheet being built isn't the next person's
        // Signed out, or into another account (in this tab or another): start the page
        // afresh, so nothing of the last account's (a sheet, a practice, a form) stays on
        // screen for the next person at this computer. A guest signing in needs no reload:
        // what they have open becomes the account's.
        location.reload();
        return;
      }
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
    knowAccount();
  }
}

setUpAccounts();
showPage();
if (atSignInAddress()) showSignInPopup();
