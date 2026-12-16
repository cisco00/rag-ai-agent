import { useCallback, useEffect, useState } from 'react';
import { RefreshCcw, Trash2 } from 'lucide-react';
import { api } from '../../../lib/api';
import { Btn, Card, Empty, ErrorNote, Field, Pill, errMsg, fmt, inputCls } from './ui';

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
  const [name, setName] = useState(''); const [sql, setSql] = useState('');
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
      await api.post('/goals', { name, metric_sql: sql, target_value: Number(target), direction: dir });
      setName(''); setSql(''); setTarget(''); await load();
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
          <Field label="How it is measured" hint="A query that returns one number">
            <textarea className={`${inputCls} font-mono`} rows={3} value={sql} onChange={e => setSql(e.target.value)}
              placeholder="SELECT SUM(amount) FROM orders WHERE status = 'paid'" />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Target"><input className={inputCls} type="number" value={target} onChange={e => setTarget(e.target.value)} /></Field>
            <Field label="Success means">
              <select className={inputCls} value={dir} onChange={e => setDir(e.target.value as 'at_least' | 'at_most')}>
                <option value="at_least">At least the target</option><option value="at_most">At most the target</option>
              </select>
            </Field>
          </div>
          <ErrorNote message={error} />
          <Btn onClick={add} busy={busy} disabled={!name.trim() || !sql.trim() || target === ''}>Add goal</Btn>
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
