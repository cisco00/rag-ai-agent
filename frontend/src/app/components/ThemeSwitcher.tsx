import { useEffect, useState } from 'react';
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
