import { useCallback, useEffect, useState } from 'react';
import { RefreshCcw, Trash2 } from 'lucide-react';
import { api } from '../../../lib/api';
import { Btn, Card, Empty, ErrorNote, Field, Pill, errMsg, fmt, inputCls, TabIntro } from './ui';
import { Draft, TableSelect, TechDetails, useSchema } from './plain';

interface Goal {
  id: number; name: string; description: string | null; metric_sql: string; target_value: number;
  direction: 'at_least' | 'at_most'; warn_pct: number; last_value: number | null;
  last_status: 'on_track' | 'at_risk' | 'off_track' | 'error' | null; last_checked: string | null;
  last_error: string | null; progress_pct: number | null;
}
interface Digest { text: string; counts: Record<string, number>; total: number }

const TONE = { on_track: 'green', at_risk: 'amber', off_track: 'red', error: 'gray' } as const;
const LABEL = { on_track: 'On track', at_risk: 'At risk', off_track: 'Off track', error: 'Cannot check' } as const;

export function GoalsTab() {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [digest, setDigest] = useState<Digest | null>(null);
  const [name, setName] = useState(''); const [measure, setMeasure] = useState('');
  const [table, setTable] = useState(''); const [draft, setDraft] = useState<Draft | null>(null); const [draftFor, setDraftFor] = useState('');
  const [period, setPeriod] = useState('all_time'); const [dateCol, setDateCol] = useState('');
  const schema = useSchema();
  const [target, setTarget] = useState(''); const [dir, setDir] = useState<'at_least' | 'at_most'>('at_least');
  const [busy, setBusy] = useState(false); const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [g, d] = await Promise.all([api.get<Goal[]>('/goals'), api.get<Digest>('/goals/digest')]);
      setGoals(g); setDigest(d);
    } catch (e) { setError(errMsg(e)); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const add = async () => {
    setBusy(true); setError(null);
    try {
      const key = `${table}|${measure.trim()}|${period}|${dateCol}`;
      const d = draft && draftFor === key ? draft
        : await api.post<Draft>('/ai/draft', { kind: 'goal', description: measure, table_name: table, period, date_column: period === 'all_time' ? '' : dateCol });
      setDraft(d); setDraftFor(key);
      await api.post('/goals', { name, metric_sql: d.sql, target_value: Number(target), direction: dir });
      setName(''); setMeasure(''); setTable(''); setTarget(''); setDraft(null); setPeriod('all_time'); setDateCol(''); await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const checkAll = async () => {
    setChecking(true);
    try { await api.post('/goals/check'); await load(); } catch (e) { setError(errMsg(e)); } finally { setChecking(false); }
  };
  const remove = async (id: number) => {
    if (!window.confirm('Delete this goal?')) return;
    try { await api.delete(`/goals/${id}`); await load(); } catch (e) { setError(errMsg(e)); }
  };

  return (
    <div className="space-y-6">
      <TabIntro id="goals" />
      {digest && digest.total > 0 && (
        <Card>
          <div className="flex items-start justify-between gap-4">
            <div>
              <h3 className="font-semibold text-gray-900">How are we doing against plan?</h3>
              <pre className="text-sm text-gray-800 whitespace-pre-wrap font-sans mt-2">{digest.text}</pre>
              <p className="text-xs text-gray-600 mt-2">Goals are re-checked every morning. You are notified when one slips.</p>
            </div>
            <Btn kind="ghost" onClick={checkAll} busy={checking}><RefreshCcw className="size-4" />Check now</Btn>
          </div>
        </Card>
      )}
      <div className="grid lg:grid-cols-5 gap-6">
        <Card className="lg:col-span-2 space-y-3 self-start">
          <h3 className="font-semibold text-gray-900">Set a goal</h3>
          <Field label="Goal"><input className={inputCls} value={name} onChange={e => setName(e.target.value)} placeholder="Monthly paid revenue" /></Field>
          <Field label="Which table holds this number?"><TableSelect tables={schema.tables} value={table} onChange={setTable} loading={schema.loading} error={schema.error} /></Field>
          <Field label="What should we measure? Say it in your own words" hint="For example: total of paid orders this month">
            <textarea className={inputCls} rows={3} value={measure} onChange={e => setMeasure(e.target.value)}
              placeholder="Total amount of paid orders" />
          </Field>
          <Field label="Over what period?" hint="A goal like “monthly revenue” should be measured for one month, not all time">
            <select className={inputCls} value={period} onChange={e => setPeriod(e.target.value)}>
              <option value="all_time">All time</option>
              <option value="this_month">This month so far</option>
              <option value="last_month">Last full month</option>
              <option value="last_30_days">Last 30 days</option>
              <option value="this_year">This year so far</option>
            </select>
          </Field>
          {period !== 'all_time' && (
            <Field label="Which column says when it happened?">
              <select className={inputCls} value={dateCol} onChange={e => setDateCol(e.target.value)}>
                <option value="">Choose a date column…</option>
                {(schema.tables.find(t => t.name === table)?.columns ?? []).map(c => <option key={c.name} value={c.name}>{c.name}</option>)}
              </select>
            </Field>
          )}
          {period === 'all_time' && /\b(daily|weekly|monthly|quarterly|yearly|annual)\b/i.test(name + ' ' + measure) && (
            <p className="text-sm bg-amber-50 border border-amber-300 rounded-lg p-2 text-gray-900">
              Your goal mentions a time period, but “All time” is selected, so it will add up everything ever recorded. Choose a period above.
            </p>
          )}
          {dir === 'at_most' && /\b(revenue|sales|profit|orders|customers|signups|growth|income)\b/i.test(name + ' ' + measure) && (
            <p className="text-sm bg-amber-50 border border-amber-300 rounded-lg p-2 text-gray-900">
              “At most” means the goal fails when the number goes <i>above</i> the target. For revenue or sales you usually want “At least”.
            </p>
          )}
          <div className="grid grid-cols-2 gap-3">
            <Field label="Target"><input className={inputCls} type="number" value={target} onChange={e => setTarget(e.target.value)} /></Field>
            <Field label="Success means">
              <select className={inputCls} value={dir} onChange={e => setDir(e.target.value as 'at_least' | 'at_most')}>
                <option value="at_least">At least the target</option><option value="at_most">At most the target</option>
              </select>
            </Field>
          </div>
          <ErrorNote message={error} />
          {draft && <div className="text-sm text-gray-900"><p><b>Vela will track:</b> {draft.explanation} (today: <b>{fmt(draft.value)}</b>)</p><TechDetails sql={draft.sql} /></div>}
          <Btn onClick={add} busy={busy} disabled={!name.trim() || !table || !measure.trim() || target === '' || (period !== 'all_time' && !dateCol)}>Add goal</Btn>
        </Card>
        <div className="lg:col-span-3 space-y-3">
          {goals.length === 0 ? (
            <Card><Empty title="No goals yet" text="Add a number you care about and a target. Vela will watch it and tell you when it slips." /></Card>
          ) : goals.map(g => (
            <Card key={g.id}>
              <div className="flex items-start gap-3">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <p className="font-medium text-gray-900">{g.name}</p>
                    {g.last_status && <Pill tone={TONE[g.last_status]}>{LABEL[g.last_status]}</Pill>}
                  </div>
                  <p className="text-sm text-gray-800 mt-1">
                    {g.last_value !== null ? <><b>{fmt(g.last_value)}</b> now · target {g.direction === 'at_most' ? 'at most' : 'at least'} <b>{fmt(g.target_value)}</b></> : g.last_error || 'Not checked yet'}
                  </p>
                  <TechDetails sql={g.metric_sql} />
                  {g.progress_pct !== null && (
                    <div className="mt-2 h-2 rounded-full bg-gray-200 overflow-hidden" role="progressbar" aria-valuenow={Math.min(100, g.progress_pct)} aria-valuemin={0} aria-valuemax={100}>
                      <div className={`h-full ${g.last_status === 'on_track' ? 'bg-green-500' : g.last_status === 'at_risk' ? 'bg-amber-500' : 'bg-red-500'}`} style={{ width: `${Math.min(100, g.progress_pct)}%` }} />
                    </div>
                  )}
                </div>
                <button aria-label={`Delete ${g.name}`} onClick={() => remove(g.id)} className="p-1.5 text-gray-600 hover:text-red-600"><Trash2 className="size-4" /></button>
              </div>
            </Card>
          ))}
        </div>
      </div>
    </div>
  );
}
