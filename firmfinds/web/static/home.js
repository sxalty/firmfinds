// The home page (home.html; 2026-11-17): Prep for a job's section (its box, the run's
// progress and the finished sheet) is moved into the page's top section, so the sheet
// appears right below the bar, as on a one-box tool site (the owner's picture: a big bar, a
// small hint under it, the result below). Loaded after app.js and prep.js; does nothing on
// any other page.

const homeSlot = $("#home-prep");

if (homeSlot) {
  homeSlot.append(panels.prep);
  panels.prep.hidden = false;
}
