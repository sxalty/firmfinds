// The home page (home.html; 2026-11-17): Prep for a job's box is moved into the
// landing's raised box, and the run's progress and the finished sheet just below the landing,
// so the sheet starts where the landing ends (2026-11-18). Loaded after app.js and
// prep.js; does nothing on any other page.

const homeSlot = $("#home-prep");

if (homeSlot) {
  homeSlot.append(panels.prep);
  panels.prep.hidden = false;
  $("#home-results").append(...outputs.prep.parts());
}
