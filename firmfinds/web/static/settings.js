// Settings: how the site looks and moves, how prep sheets behave, and downloading or
// deleting what's kept; and the confirm screen used before anything is deleted.
// Loaded after app.js (see its top for the order of the page's scripts).

// ----- Settings -----
// Display (theme, text size) for everyone; account actions when signed in. Changes apply at
// once and are kept in this browser; signed in, also with the account (accounts/settings.py),
// so devices match. display-settings.js applies the browser's copy before the page is first
// drawn.

// Settings in groups, laid out from research: related settings grouped under headings
// (Android's settings guidelines), at most about five groups (Microsoft's); a choice of 2 to 5
// that applies at once as a segmented control, and an on-off one as a switch named for the
// setting (NN/g's toggle-switch guidelines); each with a one-line hint; deleting at the end.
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
// Every setting's standard value, as accounts/settings.py has them (tests/web/test_same_in_both.py
// checks they match).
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
let readerSettings = { ...storedSettings }; // as display-settings.js read them
let settingsSaveTimer = null;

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
    readerSettings = await requestJson("/api/account/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(readerSettings),
    });
    keepSettings();
  } catch (error) {
    settingsStatus(`${problemText(error)} They still apply in this browser.`);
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
  // The page reloaded after deleting the account (accounts.js): say it was deleted.
  if (sessionStorage.getItem(ACCOUNT_DELETED_KEY)) {
    sessionStorage.removeItem(ACCOUNT_DELETED_KEY);
    settingsStatus(ACCOUNT_DELETED);
  }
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
  // Only an account keeps company research; a guest's sheets are this browser's alone.
  $("#settings-delete-research").hidden = !signedIn;
}

$("#menu-settings-button").addEventListener("click", (event) => {
  event.preventDefault();
  menuDrawer.close();
  if (closeDashboardView() && onSettingsPage) return;
  if (onSettingsPage) window.scrollTo({ top: 0 });
  else goTo("/settings");
});

// A confirm screen before deleting. `action` runs on Confirm and may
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
      $("#confirm-error").textContent = typeToConfirm(phrase);
      $("#confirm-error").hidden = false;
      return;
    }
    $("#confirm-ok").disabled = true;
    try {
      await action($("#confirm-input").value);
      dialog.close();
    } catch (problem) {
      $("#confirm-error").textContent = problemText(problem);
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
      await requestJson("/api/account/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: typed }),
      });
      // Signing out reloads the page (accounts.js), so the reloaded Settings says it.
      sessionStorage.setItem(ACCOUNT_DELETED_KEY, "1");
      await auth?.auth.signOut();
      settingsStatus(ACCOUNT_DELETED);
    },
  });
});

const ACCOUNT_DELETED = "Your account and everything kept about it were deleted.";
const ACCOUNT_DELETED_KEY = "firmfinds.accountDeleted";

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
