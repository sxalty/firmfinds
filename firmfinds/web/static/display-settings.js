// Applies the reader's display settings (Settings → Theme, Text size, High contrast, Reduce
// motion) before the page is drawn, so it never flashes in the default style. Loaded in
// <head>, before the style sheet; settings.js changes the same attributes when a setting
// changes.
const DISPLAY_SETTINGS = {
  theme: ["data-theme", "system"],
  text_size: ["data-text", "normal"],
  contrast: ["data-contrast", "standard"],
  motion: ["data-motion", "system"],
};

// The top bar's color in each theme (--surface in style.css), which phone browsers use for
// their address bar.
const BAR_COLORS = { light: "#fffdf8", dark: "#161c2a" };

function applyDisplaySettings(settings) {
  const root = document.documentElement;
  for (const [name, [attribute, standard]] of Object.entries(DISPLAY_SETTINGS)) {
    const value = settings[name];
    if (value && value !== standard) root.setAttribute(attribute, value);
    else root.removeAttribute(attribute);
  }
  // Each theme-color tag answers to the device's own light or dark; a theme chosen in
  // Settings sets both to its color.
  for (const tag of document.querySelectorAll('meta[name="theme-color"]')) {
    const deviceTheme = tag.media.includes("dark") ? "dark" : "light";
    tag.content = BAR_COLORS[settings.theme in BAR_COLORS ? settings.theme : deviceTheme];
  }
}

// The settings this browser keeps; settings.js starts from them.
let storedSettings = {};
try {
  storedSettings = JSON.parse(localStorage.getItem("firmfinds-settings") || "{}");
  applyDisplaySettings(storedSettings);
} catch {
  // Private windows and blocked storage: the standard display.
}
