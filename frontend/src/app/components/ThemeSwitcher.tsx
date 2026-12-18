import { useEffect, useRef, useState } from 'react';
import { Sun, Moon, Contrast, Monitor } from 'lucide-react';
import { getThemeChoice, setThemeChoice, subscribeTheme, type ThemeChoice } from '../../lib/theme';

const OPTIONS: { id: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { id: 'light',  label: 'Light',  icon: Sun },
  { id: 'dark',   label: 'Dark',   icon: Moon },
  { id: 'grey',   label: 'Grey',   icon: Contrast },
  { id: 'system', label: 'Match system', icon: Monitor },
];

/** Compact colour-mode picker. `compact` = icons only (collapsed sidebar). */
export function ThemeSwitcher({ compact = false }: { compact?: boolean }) {
  const [choice, setChoice] = useState<ThemeChoice>(getThemeChoice());
  useEffect(() => subscribeTheme(() => setChoice(getThemeChoice())), []);

  return (
    <div role="radiogroup" aria-label="Colour mode"
         className={`keep-palette flex ${compact ? 'flex-col' : ''} gap-1 p-1 rounded-lg bg-slate-800/70 border border-slate-700/60`}>
      {OPTIONS.map(({ id, label, icon: Icon }) => {
        const active = choice === id;
        return (
          <button key={id} role="radio" aria-checked={active} aria-label={label} title={label}
                  onClick={() => setThemeChoice(id)}
                  className={`flex-1 flex items-center justify-center p-1.5 rounded-md transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 ${
                    active ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white hover:bg-slate-700'}`}>
            <Icon size={14} aria-hidden />
          </button>
        );
      })}
    </div>
  );
}

/** One small icon button that opens the four colour modes in a popover. Keeps the sidebar footer short. */
export function ThemeMenu({ placement = 'below' }: { placement?: 'below' | 'right' }) {
  const [choice, setChoice] = useState<ThemeChoice>(getThemeChoice());
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });
  const btn = useRef<HTMLButtonElement>(null);
  useEffect(() => subscribeTheme(() => setChoice(getThemeChoice())), []);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent) { if (e.key === 'Escape') setOpen(false); return; }
      if (!(e.target as HTMLElement).closest?.('[data-theme-menu]')) setOpen(false);
    };
    document.addEventListener('mousedown', close); document.addEventListener('keydown', close);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close); };
  }, [open]);

  const toggle = () => {
    const r = btn.current?.getBoundingClientRect();
    if (r) setPos(placement === 'right' ? { top: r.top, left: r.right + 8 } : { top: r.bottom + 6, left: Math.max(8, r.right - 176) });
    setOpen(o => !o);
  };
  const Current = OPTIONS.find(o => o.id === choice)?.icon ?? Sun;

  return (
    <div data-theme-menu className="relative keep-palette">
      <button ref={btn} type="button" onClick={toggle} aria-haspopup="menu" aria-expanded={open}
              aria-label="Colour mode" title="Colour mode"
              className="p-1.5 text-slate-500 hover:text-white hover:bg-slate-800 rounded-lg transition-colors shrink-0">
        <Current size={16} aria-hidden />
      </button>
      {open && (
        <div role="menu" data-theme-menu style={{ position: 'fixed', top: pos.top, left: pos.left, width: 176, zIndex: 60 }}
             className="keep-palette rounded-xl border border-slate-700 bg-slate-900 p-1 shadow-xl">
          {OPTIONS.map(({ id, label, icon: Icon }) => (
            <button key={id} role="menuitemradio" aria-checked={choice === id} onClick={() => { setThemeChoice(id); setOpen(false); }}
                    className={`w-full flex items-center gap-2 px-3 py-2 rounded-lg text-sm ${choice === id ? 'bg-blue-600 text-white' : 'text-slate-300 hover:bg-slate-800'}`}>
              <Icon size={14} aria-hidden /> {label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
