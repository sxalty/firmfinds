// The side lists beside a sheet (its sections on the left, saved prep sheets on the
// right) and the Menu, which holds them on a phone.
// Loaded after app.js (see its top for the order of the page's scripts).

// ----- Side panels: the sheet's sections (left) and saved prep sheets (right) -----
// On wide screens the sheet's section headings sit on the left and the saved prep sheets on
// the right: a signed-in account's (any device), or this browser's for guests. On narrower
// screens both are in the Menu.

// Which side panels each address has; every other page has none.
// About and Privacy and Terms have the left one only, as their table of contents.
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
  // Near the end of a short sheet the page can't scroll that section to the top, so
  // the clicked one is marked directly; scrolling by hand takes over from here.
  markedByClickAt = Date.now();
  markCurrentSection(section);
}

// The headings the left panel lists: the open sheet's sections, or, on About and Privacy
// and Terms, the page's headings, big and small alike (like a sheet's list).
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
// can't reach the top, so the list would otherwise stop before them); it is shown in bold.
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
// a panel: the open sheet's sections and the saved prep sheets, then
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
// Clicks on the panel's own blank space also land on the dialog itself, so the click's
// position, not its target, tells the two apart.
menuDrawer.addEventListener("click", (event) => {
  if (event.target !== menuDrawer) return;
  const box = menuDrawer.getBoundingClientRect();
  const inside =
    event.clientX >= box.left &&
    event.clientX <= box.right &&
    event.clientY >= box.top &&
    event.clientY <= box.bottom;
  if (!inside) menuDrawer.close();
});
