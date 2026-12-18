import { ReactNode, useState } from 'react';
import { Loader2, HelpCircle, ChevronDown } from 'lucide-react';
import { sectionById } from './copy';

export const inputCls =
  'w-full px-3 py-2 text-sm rounded-lg border border-gray-300 bg-white text-gray-900 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500';

export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`bg-white rounded-xl border border-gray-200 p-5 ${className}`}>{children}</div>;
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="block text-sm font-medium text-gray-800 mb-1">{label}</span>
      {children}
      {hint && <span className="block text-xs text-gray-600 mt-1">{hint}</span>}
    </label>
  );
}

export function Btn({
  children, onClick, busy, disabled, kind = 'primary', type = 'button',
}: {
  children: ReactNode; onClick?: () => void; busy?: boolean; disabled?: boolean;
  kind?: 'primary' | 'ghost' | 'danger'; type?: 'button' | 'submit';
}) {
  const styles = {
    primary: 'bg-blue-600 text-white hover:bg-blue-700',
    ghost: 'border border-gray-300 text-gray-800 hover:bg-gray-100',
    danger: 'text-red-700 hover:bg-red-50 border border-red-200',
  }[kind];
  return (
    <button
      type={type} onClick={onClick} disabled={busy || disabled}
      className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium disabled:opacity-50 ${styles}`}
    >
      {busy && <Loader2 className="size-4 animate-spin" />}
      {children}
    </button>
  );
}

export function ErrorNote({ message }: { message: string | null }) {
  if (!message) return null;
  return <div role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{message}</div>;
}

export function Empty({ title, text }: { title: string; text: string }) {
  return (
    <div className="text-center py-10">
      <p className="font-medium text-gray-900">{title}</p>
      <p className="text-sm text-gray-600 mt-1 max-w-md mx-auto">{text}</p>
    </div>
  );
}

export function Pill({ tone, children }: { tone: 'green' | 'amber' | 'red' | 'blue' | 'gray'; children: ReactNode }) {
  const t = {
    green: 'bg-green-100 text-green-800', amber: 'bg-amber-100 text-amber-800',
    red: 'bg-red-100 text-red-800', blue: 'bg-blue-100 text-blue-800', gray: 'bg-gray-100 text-gray-800',
  }[tone];
  return <span className={`inline-block px-2 py-0.5 rounded-full text-xs font-medium ${t}`}>{children}</span>;
}

export const errMsg = (e: unknown) => {
  const m = e instanceof Error ? e.message : '';
  if (!m) return 'Something went wrong.';
  if (/\b403\b|forbidden|not allowed|permission/i.test(m) && !/NOT_A_GROUP/.test(m)) {
    return 'You don\'t have permission to change this. Ask an organisation admin to do it, or to give you access.';
  }
  if (/\b(401)\b|expired|not authenticated/i.test(m)) return 'Your session has expired. Please sign in again.';
  if (/No database is connected|No database configured/i.test(m)) return 'Connect a database or import a file first, then come back here.';
  return m;
};

export const fmt = (n: number | null | undefined, digits = 2) =>
  n === null || n === undefined ? '–' : n.toLocaleString(undefined, { maximumFractionDigits: digits });


/** "What is this for?" panel at the top of each section. Remembers if you closed it. */
export function TabIntro({ id }: { id: 'health' | 'glossary' | 'segments' | 'goals' | 'decisions' | 'whatif' }) {
  const c = sectionById(id);
  const key = `vela_hub_intro_${id}`;
  const [open, setOpen] = useState(() => {
    try { return localStorage.getItem(key) !== 'closed'; } catch { return true; }
  });
  if (!c) return null;
  const toggle = () => {
    setOpen(o => {
      try { localStorage.setItem(key, o ? 'closed' : 'open'); } catch { /* ignore */ }
      return !o;
    });
  };
  return (
    <div className="mb-5 rounded-xl border border-blue-200 bg-blue-50 lg:col-span-5">
      <button type="button" onClick={toggle} aria-expanded={open}
        className="w-full flex items-center gap-2 px-4 py-2.5 text-left text-sm font-medium text-blue-900">
        <HelpCircle className="size-4 shrink-0" aria-hidden />
        <span className="flex-1">What is this for? <span className="font-normal text-blue-800">{c.question}</span></span>
        <ChevronDown className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden />
      </button>
      {open && (
        <div className="px-4 pb-4 text-sm text-gray-900 space-y-2">
          <p>{c.what}</p>
          <p><b>Example:</b> {c.example}</p>
          <p><b>What Vela does with it:</b> {c.payoff}</p>
        </div>
      )}
    </div>
  );
}
