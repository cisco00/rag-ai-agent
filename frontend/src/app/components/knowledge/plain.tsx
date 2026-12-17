import { useEffect, useState } from 'react';
import { api } from '../../../lib/api';
import { inputCls } from './ui';

export interface TableInfo { name: string; columns: { name: string; type: string }[]; usable?: boolean }
export interface Draft { sql: string; explanation: string; table: string; value: number }

/** Tables and columns of the connected data, loaded once for dropdowns. */
export function useSchema() {
  const [tables, setTables] = useState<TableInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.get<TableInfo[]>('/schema')
      .then(t => { if (live) setTables(t); })
      .catch(e => { if (live) setError(/No database/i.test(String(e?.message)) ? 'Connect a database or import a file first, then pick a table here.' : 'Could not load your tables. Check your connection and try again.'); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, []);
  return { tables, loading, error };
}

/** Dropdown of the user's tables, with a hint listing the columns of the chosen one. */
export function TableSelect({ tables, value, onChange, loading, error, optional }: {
  tables: TableInfo[]; value: string; onChange: (v: string) => void;
  loading?: boolean; error?: string | null; optional?: boolean;
}) {
  const picked = tables.find(t => t.name === value);
  return (
    <div>
      <select className={inputCls} value={value} onChange={e => onChange(e.target.value)} disabled={loading || tables.length === 0}>
        <option value="">{loading ? 'Loading tables…' : optional ? 'Choose a table (optional)' : 'Choose a table…'}</option>
        {tables.map(t => (
          <option key={t.name} value={t.name} disabled={t.usable === false}>
            {t.name}{t.usable === false ? ' (name not supported — rename it in Data Manager)' : ''}
          </option>
        ))}
      </select>
      {error && tables.length === 0 && <p className="text-xs text-amber-700 mt-1">{error}</p>}
      {!loading && !error && tables.length === 0 && <p className="text-xs text-amber-700 mt-1">No tables found yet. Import a file or connect a database first.</p>}
      {picked && picked.columns.length > 0 && (
        <p className="text-xs text-gray-600 mt-1">Has: {picked.columns.slice(0, 12).map(c => c.name).join(', ')}{picked.columns.length > 12 ? '…' : ''}</p>
      )}
    </div>
  );
}

/** Collapsed technical view for people who want to see what the AI wrote. */
export function TechDetails({ sql }: { sql: string }) {
  return (
    <details className="text-xs text-gray-700 mt-1">
      <summary className="cursor-pointer select-none">Show technical details</summary>
      <code className="block mt-1 break-words bg-gray-50 border border-gray-200 rounded p-2 text-gray-800">{sql}</code>
    </details>
  );
}

/** Table dropdown + plain-English box + "Let Vela set it up": yields a tested one-number query. */
export function MeasurePicker({ tables, loading, error, placeholder, onChange }: {
  tables: TableInfo[]; loading?: boolean; error?: string | null; placeholder: string;
  onChange: (sql: string) => void;
}) {
  const [table, setTable] = useState(''); const [text, setText] = useState('');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const reset = () => { if (draft) { setDraft(null); onChange(''); } };
  const go = async () => {
    setBusy(true); setErr(null);
    try {
      const d = await api.post<Draft>('/ai/draft', { kind: 'goal', description: text, table_name: table });
      setDraft(d); onChange(d.sql);
    } catch (e) {
      const m = e as { message?: string };
      setErr(m?.message || 'Could not set that up. Try describing it differently.');
    } finally { setBusy(false); }
  };
  return (
    <div className="space-y-2">
      <TableSelect tables={tables} value={table} onChange={v => { setTable(v); reset(); }} loading={loading} error={error} />
      <textarea className={inputCls} rows={2} value={text} placeholder={placeholder}
        onChange={e => { setText(e.target.value); reset(); }} />
      <button type="button" disabled={busy || !table || !text.trim()} onClick={go}
        className="text-sm px-3 py-1.5 rounded-lg border border-gray-300 text-gray-800 hover:bg-gray-100 disabled:opacity-50">
        {busy ? 'Setting up…' : 'Let Vela set it up'}
      </button>
      {err && <p className="text-sm text-red-700">{err}</p>}
      {draft && (
        <div className="text-sm text-gray-900">
          <p><b>Vela will use:</b> {draft.explanation} (today: <b>{Number(draft.value).toLocaleString(undefined, { maximumFractionDigits: 2 })}</b>)</p>
          <TechDetails sql={draft.sql} />
        </div>
      )}
    </div>
  );
}
