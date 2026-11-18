// Applies the reader's display settings (Settings → Theme, Text size, High contrast, Reduce
// motion) before
// the page is drawn, so it never flashes in the default style. Loaded in <head>, before the
// style sheet; app.js changes the same attributes when a setting changes.
const DISPLAY_SETTINGS = {
  theme: ["data-theme", "system"],
  text_size: ["data-text", "normal"],
  contrast: ["data-contrast", "standard"],
  motion: ["data-motion", "system"],
};

function applyDisplaySettings(settings) {
  const root = document.documentElement;
  for (const [name, [attribute, standard]] of Object.entries(DISPLAY_SETTINGS)) {
    const value = settings[name];
    if (value && value !== standard) root.setAttribute(attribute, value);
    else root.removeAttribute(attribute);
  }
}

try {
  applyDisplaySettings(JSON.parse(localStorage.getItem("firmfinds-settings") || "{}"));
} catch {
  // Private windows and blocked storage: the standard display.
}
