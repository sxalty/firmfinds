// Hover previews of citations, progress steps and copyable details.
// Loaded after app.js (see its top for the order of the page's scripts).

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

// What each progress line the server sends means (core/steps.py; tests/web/test_same_in_both.py
// checks every line has one).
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
