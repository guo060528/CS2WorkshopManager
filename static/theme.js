/* Apply the saved color theme before first paint to avoid a flash of the wrong theme. */
(() => {
  const KEY = "cs2mm-theme";
  const root = document.documentElement;
  const prefersLight = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches;
  let saved = null;
  try {
    saved = localStorage.getItem(KEY);
  } catch {
    saved = null;
  }
  const theme = saved === "light" || saved === "dark" ? saved : prefersLight ? "light" : "dark";
  root.setAttribute("data-theme", theme);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", theme === "light" ? "#f4f5f7" : "#0a0c10");
})();
