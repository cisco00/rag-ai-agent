import { useCallback, useEffect, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { api } from '../../../lib/api';
import { MeasurePicker, useSchema } from './plain';
import { Btn, Card, Empty, ErrorNote, Field, Pill, errMsg, fmt, inputCls, TabIntro } from './ui';

interface Decision {
  id: number; title: string; rationale: string | null; source: string | null; metric_name: string | null;
  metric_sql: string | null; expected_direction: 'up' | 'down' | null; baseline_value: number | null;
  review_on: string | null; outcome_value: number | null; outcome_verdict: 'worked' | 'no_change' | 'worse' | null;
  status: string; created_by: string | null; created_at: string; change_pct?: number | null;
}
const VERDICT = { worked: ['green', 'It worked'], no_change: ['gray', 'No clear change'], worse: ['red', 'Went the wrong way'] } as const;

export function DecisionsTab() {
  const [items, setItems] = useState<Decision[]>([]);
  const [title, setTitle] = useState(''); const [why, setWhy] = useState('');
  const [mname, setMname] = useState(''); const [msql, setMsql] = useState('');
  const [dir, setDir] = useState<'up' | 'down'>('up'); const [review, setReview] = useState('');
  const [busy, setBusy] = useState(false); const [reviewing, setReviewing] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const schema = useSchema(); const [pickerKey, setPickerKey] = useState(0);

  const load = useCallback(async () => {
    try { setItems(await api.get<Decision[]>('/decisions')); } catch (e) { setError(errMsg(e)); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const add = async () => {
    setBusy(true); setError(null);
    try {
      await api.post('/decisions', {
        title, rationale: why || null, metric_name: mname || null, metric_sql: msql || null,
        expected_direction: dir, review_on: review || null,
      });
      setTitle(''); setWhy(''); setMname(''); setMsql(''); setReview(''); setPickerKey(k => k + 1); await load();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const doReview = async (id: number) => {
    setReviewing(id); setError(null);
    try { await api.post(`/decisions/${id}/review`); await load(); } catch (e) { setError(errMsg(e)); } finally { setReviewing(null); }
  };
  const remove = async (id: number) => {
    if (!window.confirm('Delete this decision?')) return;
    try { await api.delete(`/decisions/${id}`); await load(); } catch (e) { setError(errMsg(e)); }
  };
  const today = new Date().toISOString().slice(0, 10);

  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <TabIntro id="decisions" />
      <Card className="lg:col-span-2 space-y-3 self-start">
        <h3 className="font-semibold text-gray-900">Log a decision</h3>
        <p className="text-sm text-gray-700">Record what you decided and why. Vela takes a “before” reading now so you can see later whether it worked.</p>
        <Field label="Decision"><input className={inputCls} value={title} onChange={e => setTitle(e.target.value)} placeholder="Restock the two best-sellers in West" /></Field>
        <Field label="Why"><textarea className={inputCls} rows={2} value={why} onChange={e => setWhy(e.target.value)} placeholder="Investigation showed stock-outs drove the drop" /></Field>
        <Field label="Number to watch (optional)" hint="Say what to measure and pick the table. Vela takes a before-reading and checks again later.">
          <input className={`${inputCls} mb-2`} value={mname} onChange={e => setMname(e.target.value)} placeholder="Name, e.g. West paid revenue" />
          <MeasurePicker key={pickerKey} tables={schema.tables} loading={schema.loading} error={schema.error}
            placeholder="Total amount of paid orders in the West" onChange={setMsql} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Should it go"><select className={inputCls} value={dir} onChange={e => setDir(e.target.value as 'up' | 'down')}><option value="up">Up</option><option value="down">Down</option></select></Field>
          <Field label="Review on" hint={review && review < today ? 'That date has passed. You can still log it and check the result straight away.' : undefined}><input className={inputCls} type="date" value={review} onChange={e => setReview(e.target.value)} /></Field>
        </div>
        <ErrorNote message={error} />
        <Btn onClick={add} busy={busy} disabled={!title.trim()}>Log decision</Btn>
      </Card>
      <div className="lg:col-span-3 space-y-3">
        {items.length === 0 ? <Card><Empty title="No decisions logged" text="When an investigation leads to an action, log it here and check back to see if it paid off." /></Card> :
          items.map(d => (
            <Card key={d.id}>
              <div className="flex items-start gap-3">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <p className="font-medium text-gray-900">{d.title}</p>
                    {d.outcome_verdict && <Pill tone={VERDICT[d.outcome_verdict][0]}>{VERDICT[d.outcome_verdict][1]}</Pill>}
                    {!d.outcome_verdict && d.review_on && d.review_on <= today && <Pill tone="amber">Review due</Pill>}
                  </div>
                  {d.rationale && <p className="text-sm text-gray-800 mt-1">{d.rationale}</p>}
                  {d.metric_sql && (
                    <p className="text-sm text-gray-800 mt-2">
                      {d.metric_name || 'Metric'}: before <b>{fmt(d.baseline_value)}</b>
                      {d.outcome_value !== null && <> → now <b>{fmt(d.outcome_value)}</b></>}
                      {d.review_on && <span className="text-gray-600"> · review {d.review_on}</span>}
                    </p>
                  )}
                  <p className="text-xs text-gray-600 mt-1">{d.created_by} · {new Date(d.created_at).toLocaleDateString()}</p>
                </div>
                <div className="flex flex-col gap-2 items-end">
                  {d.metric_sql && <Btn kind="ghost" onClick={() => doReview(d.id)} busy={reviewing === d.id}>{d.outcome_verdict ? 'Re-check' : 'Check result'}</Btn>}
                  <button aria-label={`Delete ${d.title}`} onClick={() => remove(d.id)} className="p-1.5 text-gray-600 hover:text-red-600"><Trash2 className="size-4" /></button>
                </div>
              </div>
            </Card>
          ))}
      </div>
    </div>
  );
}
