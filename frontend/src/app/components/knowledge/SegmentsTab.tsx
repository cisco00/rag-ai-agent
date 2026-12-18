import { useCallback, useEffect, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { api } from '../../../lib/api';
import { Btn, Card, Empty, ErrorNote, Field, errMsg, inputCls, TabIntro } from './ui';
import { Draft, TableSelect, TechDetails, useSchema } from './plain';

interface Segment { id: number; name: string; description: string | null; table_name: string; where_clause: string }
interface Preview { matching: number; total: number; share_pct: number; sample: Record<string, unknown>[] }

export function SegmentsTab({ onAsk }: { onAsk?: (question: string) => void }) {
  const [segs, setSegs] = useState<Segment[]>([]);
  const [name, setName] = useState(''); const [table, setTable] = useState('');
  const [who, setWho] = useState(''); const [desc, setDesc] = useState('');
  const [draft, setDraft] = useState<Draft | null>(null); const [draftFor, setDraftFor] = useState('');
  const schema = useSchema();
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false); const [error, setError] = useState<string | null>(null);
  const notGroup = error?.startsWith('NOT_A_GROUP:') ?? false;

  const load = useCallback(async () => {
    try { setSegs(await api.get<Segment[]>('/segments')); } catch (e) { setError(errMsg(e)); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const key = `${table}|${who.trim()}`;
  /** Ask the AI to turn the plain-English description into a tested condition (once per wording). */
  const ensureDraft = async (): Promise<Draft> => {
    if (draft && draftFor === key) return draft;
    const d = await api.post<Draft>('/ai/draft', { kind: 'segment', description: who, table_name: table });
    setDraft(d); setDraftFor(key); return d;
  };
  const bodyFor = (d: Draft) => ({ name, description: desc || null, table_name: table, where_clause: d.sql });
  const doPreview = async () => {
    setBusy(true); setError(null); setPreview(null);
    try { setPreview(await api.post<Preview>('/segments/preview', bodyFor(await ensureDraft()))); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const save = async () => {
    setBusy(true); setError(null);
    try { await api.post('/segments', bodyFor(await ensureDraft())); setName(''); setTable(''); setWho(''); setDesc(''); setPreview(null); setDraft(null); await load(); }
    catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const remove = async (id: number) => {
    if (!window.confirm('Delete this segment?')) return;
    try { await api.delete(`/segments/${id}`); await load(); } catch (e) { setError(errMsg(e)); }
  };
  const cols = preview?.sample[0] ? Object.keys(preview.sample[0]).slice(0, 6) : [];

  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <TabIntro id="segments" />
      <Card className="lg:col-span-2 space-y-3 self-start">
        <h3 className="font-semibold text-gray-900">Save a group of customers or records</h3>
        <p className="text-sm text-gray-700">Name it once, then ask about it in plain words: “How did <i>repeat buyers</i> do last month?”</p>
        <Field label="Name"><input className={inputCls} value={name} onChange={e => setName(e.target.value)} placeholder="Repeat buyers" /></Field>
        <Field label="Which table is it in?"><TableSelect tables={schema.tables} value={table} onChange={v => { setTable(v); setPreview(null); }} loading={schema.loading} error={schema.error} /></Field>
        <Field label="Who is in it? Say it in your own words" hint="For example: customers in the West who ordered more than twice">
          <textarea className={inputCls} rows={3} value={who} onChange={e => { setWho(e.target.value); setPreview(null); }} placeholder="Customers in the West who have ordered at least twice" />
        </Field>
        <Field label="Short note (optional)"><input className={inputCls} value={desc} onChange={e => setDesc(e.target.value)} /></Field>
        {notGroup ? (
          <div className="text-sm bg-amber-50 border border-amber-300 rounded-lg p-3 text-gray-900 space-y-2">
            <p><b>This looks like a question, not a group.</b> A group only says <i>which</i> customers or records to include (for example “customers in the West who ordered twice”). It doesn't calculate results.</p>
            {onAsk && <Btn onClick={() => onAsk(who.trim())}>Ask this in AI Query</Btn>}
            <p className="text-xs text-gray-700">To save a group, describe who is in it instead. Questions about results go in AI Query.</p>
          </div>
        ) : <ErrorNote message={error} />}
        {draft && draftFor === key && (
          <div className="text-sm text-gray-900">
            <p><b>Vela understood:</b> {draft.explanation || 'your description'}</p>
            <TechDetails sql={`${draft.table} where ${draft.sql}`} />
          </div>
        )}
        {preview && (
          <div className="text-sm bg-blue-50 border border-blue-200 rounded-lg p-3 text-gray-900">
            <b>{preview.matching.toLocaleString()}</b> of {preview.total.toLocaleString()} rows match ({preview.share_pct}%).
            {preview.matching === 0 && <span className="block text-amber-800 mt-1">Nothing matches. Check the wording, or that the table has this kind of data.</span>}
            {preview.matching > 0 && preview.matching === preview.total && <span className="block text-amber-800 mt-1">Every row matches, so this group is the whole table. Add more detail if you meant a subset.</span>}
            {cols.length > 0 && (
              <div className="overflow-x-auto mt-2">
                <table className="text-xs w-full"><thead><tr>{cols.map(c => <th key={c} className="text-left pr-3 text-gray-700 font-medium">{c}</th>)}</tr></thead>
                  <tbody>{preview.sample.map((r, i) => <tr key={i}>{cols.map(c => <td key={c} className="pr-3 text-gray-900">{String(r[c] ?? '')}</td>)}</tr>)}</tbody></table>
              </div>
            )}
          </div>
        )}
        <div className="flex gap-2">
          <Btn kind="ghost" onClick={doPreview} busy={busy} disabled={!table.trim() || !who.trim()}>Check it</Btn>
          <Btn onClick={save} busy={busy} disabled={!name.trim() || !table.trim() || !who.trim()}>Save segment</Btn>
        </div>
      </Card>
      <Card className="lg:col-span-3">
        <h3 className="font-semibold text-gray-900 mb-3">Saved segments</h3>
        {segs.length === 0 ? <Empty title="No groups yet" text="Try “Customers who bought twice” or “Orders over 1,000 from the West”." /> : (
          <ul className="divide-y divide-gray-200">
            {segs.map(s => (
              <li key={s.id} className="py-3 flex gap-3">
                <div className="flex-1 min-w-0">
                  <p className="font-medium text-gray-900">{s.name}</p>
                  <p className="text-sm text-gray-800 mt-0.5">{s.description || `Rows in ${s.table_name}`}</p>
                  <TechDetails sql={`${s.table_name} where ${s.where_clause}`} />
                </div>
                <button aria-label={`Delete ${s.name}`} onClick={() => remove(s.id)} className="p-1.5 text-gray-600 hover:text-red-600"><Trash2 className="size-4" /></button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
