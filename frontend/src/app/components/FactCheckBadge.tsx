/**
 * FactCheckBadge — shows how well an answer stands up against the data.
 * The quick number check arrives with the answer (response.fact_check). For long analyst reports the
 * deeper check (SQL review + claim check, POST /fact-check) runs automatically; otherwise there is a button.
 */
import { useEffect, useRef, useState } from 'react';
import { ShieldCheck, ShieldAlert, AlertTriangle, Loader2, ChevronDown, SearchCheck } from 'lucide-react';
import { api } from '../../lib/api';

export interface FactFlag { kind: string; severity: 'issue' | 'warn'; message: string; detail?: string }
export interface FactCheck {
  status: 'ok' | 'warn' | 'issues'; verified_figures: number; numbers_checked: boolean;
  sql_checked: boolean; sql_reviewed: boolean; claims_checked: number; flags: FactFlag[];
}

function merge(quick: FactCheck | null, deep: FactCheck): FactCheck {
  if (!quick || deep.numbers_checked) return deep;
  // the deeper run could not re-run the query: keep the number results we already had
  const flags = [...quick.flags.filter(f => f.kind === 'number' || f.kind === 'ranking'), ...deep.flags.filter(f => f.kind !== 'number' && f.kind !== 'ranking')];
  const status = flags.some(f => f.severity === 'issue') ? 'issues' : flags.length ? 'warn' : 'ok';
  return { ...deep, numbers_checked: quick.numbers_checked, verified_figures: quick.verified_figures, flags, status };
}

export function FactCheckBadge({ initial, question, text, sql, auto }: {
  initial?: FactCheck | null; question?: string; text: string; sql?: string; auto?: boolean;
}) {
  const [result, setResult] = useState<FactCheck | null>(initial ?? null);
  const [phase, setPhase] = useState<'idle' | 'running' | 'done' | 'failed'>('idle');
  const [open, setOpen] = useState(false);
  const started = useRef(false);

  const runDeep = async () => {
    if (!sql || phase === 'running') return;
    setPhase('running');
    try {
      const d = await api.post<FactCheck>('/fact-check', { question: question || '', response: text, sql_query: sql });
      setResult(prev => merge(prev, d));
      setPhase('done');
    } catch { setPhase('failed'); }
  };
  useEffect(() => {
    if (auto && sql && !started.current) { started.current = true; runDeep(); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auto, sql]);

  if (!result && phase === 'idle' && !sql) return null;

  const issues = result?.flags.filter(f => f.severity === 'issue').length ?? 0;
  const warns = result?.flags.filter(f => f.severity === 'warn').length ?? 0;
  const tone = !result ? 'border-gray-200 bg-gray-50 text-gray-800'
    : result.status === 'issues' ? 'border-red-200 bg-red-50 text-red-900'
    : result.status === 'warn' ? 'border-amber-200 bg-amber-50 text-amber-900'
    : 'border-emerald-200 bg-emerald-50 text-emerald-900';
  const Icon = !result ? SearchCheck : result.status === 'issues' ? ShieldAlert : result.status === 'warn' ? AlertTriangle : ShieldCheck;

  let headline = 'Fact check';
  if (result) {
    const parts: string[] = [];
    if (result.numbers_checked) parts.push(`${result.verified_figures} figure${result.verified_figures === 1 ? '' : 's'} match the data`);
    if (result.sql_reviewed || result.sql_checked && phase === 'done') parts.push('SQL reviewed');
    if (result.claims_checked) parts.push(`${result.claims_checked} claim${result.claims_checked === 1 ? '' : 's'} checked`);
    headline = issues ? `${issues} possible problem${issues === 1 ? '' : 's'} found`
      : warns ? `${warns} thing${warns === 1 ? '' : 's'} could not be verified`
      : `Checked: ${parts.join(' · ') || 'nothing to flag'}`;
  }

  return (
    <div className={`mt-4 rounded-xl border ${tone} text-sm`}>
      <div className="flex items-center gap-2 px-3 py-2">
        <Icon className="size-4 shrink-0" aria-hidden />
        <button type="button" className="flex-1 text-left font-semibold" onClick={() => setOpen(o => !o)} aria-expanded={open}
          disabled={!result || result.flags.length === 0 && phase !== 'done'}>
          {phase === 'running' ? 'Checking the SQL and the claims…' : headline}
          {result && (issues > 0 || warns > 0) && result.flags.length > 0 && !open && <span className="font-normal"> · tap to see</span>}
        </button>
        {phase === 'running' && <Loader2 className="size-4 animate-spin" aria-hidden />}
        {phase !== 'running' && sql && phase !== 'done' && (
          <button type="button" onClick={runDeep} className="text-xs font-semibold underline underline-offset-2">
            {phase === 'failed' ? 'Retry full check' : 'Run full check'}
          </button>)}
        {result && result.flags.length > 0 && (
          <ChevronDown className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden />)}
      </div>
      {open && result && result.flags.length > 0 && (
        <ul className="px-3 pb-3 space-y-2 border-t border-black/5 pt-2">
          {result.flags.map((f, i) => (
            <li key={i} className="flex gap-2">
              {f.severity === 'issue' ? <ShieldAlert className="size-4 shrink-0 mt-0.5" aria-hidden /> : <AlertTriangle className="size-4 shrink-0 mt-0.5" aria-hidden />}
              <div><p>{f.message}</p>{f.detail && <p className="text-xs opacity-80 mt-0.5">{f.detail}</p>}</div>
            </li>))}
        </ul>)}
      {phase === 'failed' && <p className="px-3 pb-2 text-xs">The deeper check could not run. The quick number check above still applies.</p>}
    </div>
  );
}
