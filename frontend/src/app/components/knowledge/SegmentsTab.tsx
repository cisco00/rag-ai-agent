import { useCallback, useEffect, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { api } from '../../../lib/api';
import { Btn, Card, Empty, ErrorNote, Field, errMsg, inputCls } from './ui';

interface Segment { id: number; name: string; description: string | null; table_name: string; where_clause: string }
interface Preview { matching: number; total: number; share_pct: number; sample: Record<string, unknown>[] }

export function SegmentsTab() {
  const [segs, setSegs] = useState<Segment[]>([]);
  const [name, setName] = useState(''); const [table, setTable] = useState('');
  const [cond, setCond] = useState(''); const [desc, setDesc] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false); const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setSegs(await api.get<Segment[]>('/segments')); } catch (e) { setError(errMsg(e)); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const body = { name, description: desc || null, table_name: table, where_clause: cond };
  const doPreview = async () => {
    setBusy(true); setError(null); setPreview(null);
    try { setPreview(await api.post<Preview>('/segments/preview', body)); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const save = async () => {
    setBusy(true); setError(null);
    try { await api.post('/segments', body); setName(''); setTable(''); setCond(''); setDesc(''); setPreview(null); await load(); }
    catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const remove = async (id: number) => {
    if (!window.confirm('Delete this segment?')) return;
    try { await api.delete(`/segments/${id}`); await load(); } catch (e) { setError(errMsg(e)); }
  };
  const cols = preview?.sample[0] ? Object.keys(preview.sample[0]).slice(0, 6) : [];

  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <Card className="lg:col-span-2 space-y-3 self-start">
        <h3 className="font-semibold text-gray-900">Save a group of customers or records</h3>
        <p className="text-sm text-gray-700">Name it once, then ask about it in plain words: “How did <i>repeat buyers</i> do last month?”</p>
        <Field label="Name"><input className={inputCls} value={name} onChange={e => setName(e.target.value)} placeholder="Repeat buyers" /></Field>
        <Field label="Table"><input className={inputCls} value={table} onChange={e => setTable(e.target.value)} placeholder="customers" /></Field>
        <Field label="Who is in it" hint="A condition on that table's columns">
          <input className={`${inputCls} font-mono`} value={cond} onChange={e => setCond(e.target.value)} placeholder="orders_count >= 2 AND region = 'West'" />
        </Field>
        <Field label="Note (optional)"><input className={inputCls} value={desc} onChange={e => setDesc(e.target.value)} /></Field>
        <ErrorNote message={error} />
        {preview && (
          <div className="text-sm bg-blue-50 border border-blue-200 rounded-lg p-3 text-gray-900">
            <b>{preview.matching.toLocaleString()}</b> of {preview.total.toLocaleString()} rows match ({preview.share_pct}%).
            {cols.length > 0 && (
              <div className="overflow-x-auto mt-2">
                <table className="text-xs w-full"><thead><tr>{cols.map(c => <th key={c} className="text-left pr-3 text-gray-700 font-medium">{c}</th>)}</tr></thead>
                  <tbody>{preview.sample.map((r, i) => <tr key={i}>{cols.map(c => <td key={c} className="pr-3 text-gray-900">{String(r[c] ?? '')}</td>)}</tr>)}</tbody></table>
              </div>
            )}
          </div>
        )}
        <div className="flex gap-2">
          <Btn kind="ghost" onClick={doPreview} busy={busy} disabled={!table.trim() || !cond.trim()}>Preview</Btn>
          <Btn onClick={save} busy={busy} disabled={!name.trim() || !table.trim() || !cond.trim()}>Save segment</Btn>
        </div>
      </Card>
      <Card className="lg:col-span-3">
        <h3 className="font-semibold text-gray-900 mb-3">Saved segments</h3>
        {segs.length === 0 ? <Empty title="No segments yet" text="Try “Customers who bought twice” or “Orders over 1,000 from the West”." /> : (
          <ul className="divide-y divide-gray-200">
            {segs.map(s => (
              <li key={s.id} className="py-3 flex gap-3">
                <div className="flex-1 min-w-0">
                  <p className="font-medium text-gray-900">{s.name}</p>
                  <code className="text-xs text-gray-700 break-words">{s.table_name} where {s.where_clause}</code>
                  {s.description && <p className="text-sm text-gray-800 mt-0.5">{s.description}</p>}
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
