/**
 * App colour theme: light, dark (Vela navy), grey (graphite) or follow the system.
 * The choice is remembered per browser.  The <html> element gets
 *   data-theme="light|dark|grey"  (drives src/styles/themes.css)
 *   class="dark"                  for dark and grey (Tailwind `dark:` variants)
 */
export type ThemeChoice = 'light' | 'dark' | 'grey' | 'system';
export type ResolvedTheme = 'light' | 'dark' | 'grey';

const KEY = 'vela_theme';
const listeners = new Set<() => void>();

export function getThemeChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    if (v === 'light' || v === 'dark' || v === 'grey' || v === 'system') return v;
  } catch { /* storage blocked */ }
  return 'system';
}

export function resolveTheme(choice: ThemeChoice = getThemeChoice()): ResolvedTheme {
  if (choice !== 'system') return choice;
  const prefersDark = typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches;
  return prefersDark ? 'dark' : 'light';
}

export function applyTheme(choice: ThemeChoice = getThemeChoice()): void {
  const resolved = resolveTheme(choice);
  const root = document.documentElement;
  root.dataset.theme = resolved;
  root.classList.toggle('dark', resolved !== 'light');
}

export function setThemeChoice(choice: ThemeChoice): void {
  try { localStorage.setItem(KEY, choice); } catch { /* ignore */ }
  applyTheme(choice);
  listeners.forEach(l => l());
}

export function subscribeTheme(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/** Call once at start-up: applies the saved theme and follows OS changes while on "system". */
export function initTheme(): void {
  applyTheme();
  window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener?.('change', () => {
    if (getThemeChoice() === 'system') applyTheme('system');
  });
}
