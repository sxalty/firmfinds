// Find on this page, in the top bar.
// Loaded after app.js (see its top for the order of the page's scripts).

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
