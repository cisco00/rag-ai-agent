/**
 * DataCatalog.tsx — every table in the connected database, what it holds and how well it is documented.
 *
 * Backend (routers/catalog.py):
 *   GET  /catalog/overview          all tables: rows, columns, coverage, notes, tags
 *   GET  /catalog/tables/{t}        real columns (type, keys) merged with descriptions
 *   PUT  /catalog/tables/{t}        table note, owner, tags
 *   POST /catalog/generate-missing  AI descriptions for tables that have none
 *   GET  /catalog/export?format=    csv | md
 * Column text itself is saved with PUT /column-descriptions/{table}/{column}.
 * The AI query engine reads these descriptions, so better text means better answers.
 */
import { useState, useEffect, useCallback, useMemo } from 'react';
import { api } from '../../lib/api';
import {
  BookOpen, RefreshCw, Sparkles, Pencil, Save, X, ChevronDown, ChevronUp, Loader2, CheckCircle2,
  AlertCircle, Search, Database, Clock, Tag, Download, Key, Link2, MessageSquare,
} from 'lucide-react';
import { ImpactButton } from './ImpactAnalysisPanel';

interface TableRow {
  table_name: string; rows: number | null; column_count: number; documented: number;
  ai: number; manual: number; last_updated?: string | null;
  description: string; owner: string; tags: string[];
}
interface Summary {
  tables: number; columns: number; documented: number; coverage_pct: number;
  tables_without_notes: number; tables_undocumented: number;
}
interface Col {
  column_name: string; data_type: string; nullable: boolean; primary_key: boolean; references?: string | null;
  description: string; generated_by: string | null; sample_values?: string | null;
}
interface Detail { table_name: string; columns: Col[]; description: string; owner: string; tags: string[] }

type Filter = 'all' | 'none' | 'partial' | 'full';
type Sort = 'name' | 'rows' | 'coverage';

function timeAgo(iso: string): string {
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return '';
  const diff = Date.now() - t;
  const mins = Math.floor(diff / 60_000), hours = Math.floor(diff / 3_600_000), days = Math.floor(diff / 86_400_000);
  if (mins < 2) return 'just now';
  if (hours < 1) return `${mins}m ago`;
  if (days < 1) return `${hours}h ago`;
  if (days < 30) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}
const fmtRows = (n: number | null) => n === null ? '—' : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `${Math.round(n / 1e3)}K` : n.toLocaleString();
const coverage = (t: TableRow) => t.column_count ? Math.min(100, Math.round(100 * t.documented / t.column_count)) : 0;
const parseSamples = (s?: string | null): string => {
  if (!s) return '';
  try { const v = JSON.parse(s); return Array.isArray(v) ? v.slice(0, 5).join(', ') : String(v); } catch { return s; }
};

function CoverageBar({ pct }: { pct: number }) {
  const color = pct >= 80 ? 'bg-emerald-500' : pct >= 40 ? 'bg-amber-500' : 'bg-red-400';
  return (
    <div className="flex items-center gap-2" title={`${pct}% of columns have a description`}>
      <div className="h-1.5 w-20 rounded-full bg-slate-200 overflow-hidden"><div className={`h-full ${color}`} style={{ width: `${pct}%` }} /></div>
      <span className="text-xs text-slate-600 tabular-nums">{pct}%</span>
    </div>
  );
}

function ColumnRow({ col, table, onSave, onNavigate }: {
  col: Col; table: string; onSave: (c: string, d: string) => Promise<void>; onNavigate?: (v: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(col.description);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState('');
  const save = async () => {
    if (!draft.trim()) { setErr('Write a short description first.'); return; }
    setSaving(true); setErr('');
    try { await onSave(col.column_name, draft.trim()); setEditing(false); }
    catch (e: any) { setErr(e?.message || 'Could not save.'); }
    finally { setSaving(false); }
  };
  const samples = parseSamples(col.sample_values);
  return (
    <div className="flex flex-col sm:flex-row sm:items-start gap-2 sm:gap-3 py-3 border-b border-slate-100 last:border-0 group">
      <div className="sm:w-56 shrink-0 min-w-0">
        <div className="flex items-center gap-1.5 flex-wrap">
          <span className="font-mono text-sm font-semibold text-slate-800 break-all">{col.column_name}</span>
          {col.primary_key && <span title="Primary key: uniquely identifies each row" className="inline-flex items-center gap-0.5 text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-800"><Key className="size-2.5" />key</span>}
          {col.references && <span title={`Links to ${col.references}`} className="inline-flex items-center gap-0.5 text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-sky-100 text-sky-800"><Link2 className="size-2.5" />{col.references}</span>}
        </div>
        <span className="text-[11px] text-slate-500 font-mono">{col.data_type}{col.nullable ? '' : ' · required'}</span>
      </div>
      <div className="flex-1 min-w-0">
        {editing ? (
          <div className="flex items-start gap-2">
            <textarea autoFocus value={draft} onChange={e => setDraft(e.target.value)} rows={2} aria-label={`Description of ${col.column_name}`}
              className="flex-1 px-3 py-1.5 text-sm border-2 border-blue-300 rounded-xl focus:outline-none focus:border-blue-500 resize-none"
              placeholder="What does this column hold? e.g. “Order total in USD, after discounts”" />
            <div className="flex flex-col gap-1">
              <button onClick={save} disabled={saving} className="p-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg disabled:opacity-60" title="Save" aria-label="Save">
                {saving ? <Loader2 className="size-3.5 animate-spin" /> : <Save className="size-3.5" />}
              </button>
              <button onClick={() => { setEditing(false); setDraft(col.description); setErr(''); }} className="p-1.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg" title="Cancel" aria-label="Cancel"><X className="size-3.5" /></button>
            </div>
          </div>
        ) : (
          <div className="flex items-start gap-2">
            <p className={`flex-1 text-sm leading-relaxed ${col.description ? 'text-slate-800' : 'text-amber-700 italic'}`}>
              {col.description || 'Not described yet'}
              {col.description && col.generated_by && (
                <span className={`ml-2 text-[10px] font-bold uppercase px-1.5 py-0.5 rounded-full not-italic ${col.generated_by === 'manual' ? 'bg-blue-100 text-blue-700' : 'bg-violet-100 text-violet-700'}`}>
                  {col.generated_by === 'manual' ? 'written by you' : 'AI'}
                </span>)}
            </p>
            <div className="flex items-center gap-1.5 shrink-0 sm:opacity-0 sm:group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
              <ImpactButton table={table} column={col.column_name} onNavigate={onNavigate} />
              <button onClick={() => setEditing(true)} className="p-1 text-slate-500 hover:text-blue-600 rounded-lg" title={col.description ? 'Edit description' : 'Add description'} aria-label="Edit description"><Pencil className="size-3.5" /></button>
            </div>
          </div>
        )}
        {err && <p className="text-xs text-red-600 mt-1">{err}</p>}
        {samples && !editing && (
          <div className="mt-1 flex items-center gap-1"><Tag className="size-3 text-slate-400" /><span className="text-[11px] text-slate-500 font-mono truncate max-w-md">e.g. {samples}</span></div>
        )}
      </div>
    </div>
  );
}

function TableNotes({ detail, onSaved }: { detail: Detail; onSaved: (d: { description: string; owner: string; tags: string[] }) => void }) {
  const [editing, setEditing] = useState(false);
  const [desc, setDesc] = useState(detail.description);
  const [owner, setOwner] = useState(detail.owner);
  const [tags, setTags] = useState(detail.tags.join(', '));
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState('');
  const save = async () => {
    setSaving(true); setErr('');
    try {
      const r = await api.put<{ description: string; owner: string; tags: string[] }>(
        `/catalog/tables/${encodeURIComponent(detail.table_name)}`,
        { description: desc, owner, tags: tags.split(',').map(t => t.trim()).filter(Boolean) });
      onSaved(r); setEditing(false);
    } catch (e: any) { setErr(e?.message || 'Could not save.'); }
    finally { setSaving(false); }
  };
  if (!editing) {
    return (
      <div className="flex items-start gap-3 py-3">
        <div className="flex-1 min-w-0">
          <p className={`text-sm ${detail.description ? 'text-slate-800' : 'text-amber-700 italic'}`}>
            {detail.description || 'No note about this table yet. Say what one row means, e.g. “One row per customer order”.'}
          </p>
          {(detail.owner || detail.tags.length > 0) && (
            <p className="text-xs text-slate-600 mt-1.5 flex flex-wrap gap-1.5 items-center">
              {detail.owner && <span>Owner: <b>{detail.owner}</b></span>}
              {detail.tags.map(t => <span key={t} className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700">#{t}</span>)}
            </p>)}
        </div>
        <button onClick={() => setEditing(true)} className="text-xs font-medium text-blue-700 hover:underline shrink-0">Edit note</button>
      </div>
    );
  }
  return (
    <div className="py-3 space-y-2">
      <label className="block text-xs font-medium text-slate-700">What is this table?
        <textarea value={desc} onChange={e => setDesc(e.target.value)} rows={2} maxLength={2000}
          className="mt-1 w-full px-3 py-1.5 text-sm border-2 border-slate-200 rounded-xl focus:outline-none focus:border-blue-400"
          placeholder="One row per customer order, loaded nightly from the shop." />
      </label>
      <div className="grid sm:grid-cols-2 gap-2">
        <label className="block text-xs font-medium text-slate-700">Who looks after it? (optional)
          <input value={owner} onChange={e => setOwner(e.target.value)} className="mt-1 w-full px-3 py-1.5 text-sm border-2 border-slate-200 rounded-xl focus:outline-none focus:border-blue-400" placeholder="Finance team" />
        </label>
        <label className="block text-xs font-medium text-slate-700">Tags, separated by commas (optional)
          <input value={tags} onChange={e => setTags(e.target.value)} className="mt-1 w-full px-3 py-1.5 text-sm border-2 border-slate-200 rounded-xl focus:outline-none focus:border-blue-400" placeholder="sales, core" />
        </label>
      </div>
      {err && <p className="text-xs text-red-600">{err}</p>}
      <div className="flex gap-2">
        <button onClick={save} disabled={saving} className="px-3 py-1.5 text-sm font-medium bg-blue-600 text-white rounded-lg disabled:opacity-60">{saving ? 'Saving…' : 'Save'}</button>
        <button onClick={() => setEditing(false)} className="px-3 py-1.5 text-sm font-medium border border-slate-300 rounded-lg text-slate-700">Cancel</button>
      </div>
    </div>
  );
}

interface DataCatalogProps { onNavigate?: (view: string) => void; onAsk?: (q: string) => void }

export function DataCatalog({ onNavigate, onAsk }: DataCatalogProps = {}) {
  const [tables, setTables] = useState<TableRow[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [details, setDetails] = useState<Record<string, Detail>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState<string | null>(null);
  const [regenFor, setRegenFor] = useState<string | null>(null);
  const [bulk, setBulk] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [sort, setSort] = useState<Sort>('name');
  const [onlyMissing, setOnlyMissing] = useState(false);

  const showFlash = (m: string) => { setFlash(m); setTimeout(() => setFlash(null), 5000); };

  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const r = await api.get<{ tables: TableRow[]; summary: Summary }>('/catalog/overview');
      setTables(r.tables); setSummary(r.summary);
    } catch (e: any) { setError(e?.message || 'Could not load the catalog.'); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const loadDetail = useCallback(async (t: string) => {
    setDetailLoading(t);
    try {
      const d = await api.get<Detail>(`/catalog/tables/${encodeURIComponent(t)}`);
      setDetails(p => ({ ...p, [t]: d }));
    } catch (e: any) { setError(e?.message || 'Could not load this table.'); }
    finally { setDetailLoading(null); }
  }, []);

  const select = (t: string) => {
    if (selected === t) { setSelected(null); return; }
    setSelected(t); setOnlyMissing(false);
    if (!details[t]) loadDetail(t);
  };

  const saveColumn = async (table: string, col: string, desc: string) => {
    await api.put(`/column-descriptions/${encodeURIComponent(table)}/${encodeURIComponent(col)}`, { description: desc });
    setDetails(p => ({ ...p, [table]: { ...p[table], columns: p[table].columns.map(c => c.column_name === col ? { ...c, description: desc, generated_by: 'manual' } : c) } }));
    load();
  };

  const regenerate = async (table: string) => {
    setRegenFor(table); setError(null);
    try {
      await api.post(`/column-descriptions/${encodeURIComponent(table)}/regenerate`, {});
      showFlash(`Writing descriptions for “${table}”. This takes a few seconds.`);
      setTimeout(() => { loadDetail(table); load(); }, 6000);
    } catch (e: any) { setError(e?.message || 'Could not start the AI refresh.'); }
    finally { setRegenFor(null); }
  };

  const generateMissing = async () => {
    setBulk(true); setError(null);
    try {
      const r = await api.post<{ queued: string[] }>('/catalog/generate-missing', {});
      showFlash(r.queued.length ? `Writing descriptions for ${r.queued.length} table${r.queued.length === 1 ? '' : 's'}. Refresh in a minute.` : 'Every table already has descriptions.');
      setTimeout(load, 8000);
    } catch (e: any) { setError(e?.message || 'Could not start the AI descriptions.'); }
    finally { setBulk(false); }
  };

  const download = async (fmt: 'csv' | 'md') => {
    try {
      const text = await api.get<string>(`/catalog/export?format=${fmt}`);
      const url = URL.createObjectURL(new Blob([text], { type: fmt === 'csv' ? 'text/csv' : 'text/markdown' }));
      const a = document.createElement('a'); a.href = url; a.download = `data-catalog.${fmt}`; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e: any) { setError(e?.message || 'Export failed.'); }
  };

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    let list = tables.filter(t => !q || t.table_name.toLowerCase().includes(q) || t.description.toLowerCase().includes(q) || t.tags.some(g => g.includes(q)));
    list = list.filter(t => {
      const c = coverage(t);
      return filter === 'all' || (filter === 'none' && c === 0) || (filter === 'partial' && c > 0 && c < 100) || (filter === 'full' && c === 100);
    });
    return [...list].sort((a, b) =>
      sort === 'rows' ? (b.rows ?? -1) - (a.rows ?? -1) : sort === 'coverage' ? coverage(a) - coverage(b) : a.table_name.localeCompare(b.table_name));
  }, [tables, search, filter, sort]);

  const chip = (id: Filter, label: string) => (
    <button key={id} onClick={() => setFilter(id)} aria-pressed={filter === id}
      className={`px-3 py-1.5 rounded-full text-xs font-medium border ${filter === id ? 'bg-blue-600 text-white border-blue-600' : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'}`}>{label}</button>
  );

  return (
    <div className="p-6 max-w-5xl mx-auto space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-start gap-4 min-w-0">
          <div className="p-3 bg-blue-50 rounded-2xl"><BookOpen className="size-7 text-blue-600" /></div>
          <div className="min-w-0">
            <h1 className="text-2xl font-black text-slate-900">Data Catalog</h1>
            <p className="text-sm text-slate-600 mt-0.5 max-w-xl">A guide to your data: what each table is and what each column means. Vela reads it to understand your questions, so the more you describe, the better the answers.</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button onClick={generateMissing} disabled={bulk || loading || !tables.length} className="flex items-center gap-2 px-3 py-2 bg-violet-600 hover:bg-violet-700 text-white rounded-xl text-sm font-medium disabled:opacity-50">
            {bulk ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />} Describe everything missing
          </button>
          <button onClick={() => download('csv')} disabled={!tables.length} className="flex items-center gap-2 px-3 py-2 border border-slate-300 text-slate-700 rounded-xl hover:bg-slate-50 text-sm font-medium disabled:opacity-50"><Download className="size-4" /> CSV</button>
          <button onClick={() => download('md')} disabled={!tables.length} className="flex items-center gap-2 px-3 py-2 border border-slate-300 text-slate-700 rounded-xl hover:bg-slate-50 text-sm font-medium disabled:opacity-50"><Download className="size-4" /> Markdown</button>
          <button onClick={load} disabled={loading} aria-label="Refresh" className="flex items-center gap-2 px-3 py-2 border border-slate-300 text-slate-700 rounded-xl hover:bg-slate-50 text-sm font-medium"><RefreshCw className={`size-4 ${loading ? 'animate-spin text-blue-500' : ''}`} /></button>
        </div>
      </div>

      {flash && <div role="status" className="flex items-center gap-2 p-3 bg-emerald-50 border border-emerald-200 rounded-xl text-emerald-900 text-sm font-medium"><CheckCircle2 className="size-4 shrink-0" />{flash}</div>}
      {error && <div role="alert" className="flex items-start gap-2 p-3 bg-red-50 border border-red-200 rounded-xl text-red-800 text-sm"><AlertCircle className="size-4 shrink-0 mt-0.5" />{error}</div>}

      {summary && summary.tables > 0 && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {[
            { label: 'Tables', value: summary.tables },
            { label: 'Columns described', value: `${summary.coverage_pct}%`, sub: `${summary.documented} of ${summary.columns}` },
            { label: 'Tables with no descriptions', value: summary.tables_undocumented, warn: summary.tables_undocumented > 0 },
            { label: 'Tables with no note', value: summary.tables_without_notes, warn: summary.tables_without_notes > 0 },
          ].map(s => (
            <div key={s.label} className="bg-white border border-slate-200 rounded-2xl p-4">
              <p className="text-xs text-slate-600">{s.label}</p>
              <p className={`text-2xl font-bold mt-1 ${s.warn ? 'text-amber-700' : 'text-slate-900'}`}>{s.value}</p>
              {s.sub && <p className="text-xs text-slate-500">{s.sub}</p>}
            </div>))}
        </div>)}

      <div className="space-y-3">
        <div className="relative">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 size-4 text-slate-500" />
          <input type="text" aria-label="Search tables" placeholder="Search by table name, note or tag…" value={search} onChange={e => setSearch(e.target.value)}
            className="w-full pl-9 pr-4 py-2.5 border-2 border-slate-200 rounded-xl text-sm focus:outline-none focus:border-blue-400 bg-white" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {chip('all', 'All')}{chip('none', 'Not described')}{chip('partial', 'Partly described')}{chip('full', 'Fully described')}
          <label className="ml-auto text-xs text-slate-700 flex items-center gap-2">Sort by
            <select value={sort} onChange={e => setSort(e.target.value as Sort)} className="border border-slate-300 rounded-lg px-2 py-1 text-xs bg-white">
              <option value="name">Name</option><option value="rows">Most rows</option><option value="coverage">Least described</option>
            </select>
          </label>
        </div>
      </div>

      {loading ? (
        <div className="flex items-center justify-center py-16"><Loader2 className="size-8 animate-spin text-slate-400" /></div>
      ) : shown.length === 0 ? (
        <div className="text-center py-16 bg-slate-50 rounded-2xl border-2 border-dashed border-slate-200">
          <BookOpen className="size-10 text-slate-400 mx-auto mb-3" />
          <p className="font-bold text-slate-700">{tables.length === 0 ? 'No tables yet' : 'No tables match'}</p>
          <p className="text-sm text-slate-600 mt-1">{tables.length === 0 ? 'Import data or connect a database and your tables will appear here.' : 'Try a different search or filter.'}</p>
        </div>
      ) : (
        <div className="space-y-3">
          {shown.map(t => {
            const open = selected === t.table_name;
            const d = details[t.table_name];
            const cols = d ? (onlyMissing ? d.columns.filter(c => !c.description) : d.columns) : [];
            return (
              <div key={t.table_name} className={`bg-white border rounded-2xl overflow-hidden ${open ? 'border-blue-300 shadow-md' : 'border-slate-200'}`}>
                <div className="flex items-center gap-3 p-4">
                  <button type="button" onClick={() => select(t.table_name)} aria-expanded={open} className="flex items-center gap-3 flex-1 min-w-0 text-left">
                    <div className="p-2 bg-slate-100 rounded-xl shrink-0"><Database className="size-4 text-slate-700" /></div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-x-3 gap-y-1 flex-wrap">
                        <span className="font-bold text-slate-900 font-mono text-sm break-all">{t.table_name}</span>
                        <span className="text-xs text-slate-600">{fmtRows(t.rows)} rows · {t.column_count} columns</span>
                        {t.last_updated && <span className="flex items-center gap-1 text-[11px] text-slate-600 bg-slate-100 px-2 py-0.5 rounded-full"><Clock className="size-2.5" />Updated {timeAgo(t.last_updated)}</span>}
                      </div>
                      {t.description && <p className="text-xs text-slate-600 mt-0.5 truncate">{t.description}</p>}
                      {t.tags.length > 0 && <div className="mt-1 flex flex-wrap gap-1">{t.tags.map(g => <span key={g} className="text-[10px] px-1.5 py-0.5 rounded-full bg-slate-100 text-slate-700">#{g}</span>)}</div>}
                    </div>
                    <CoverageBar pct={coverage(t)} />
                    {open ? <ChevronUp className="size-4 text-slate-500 shrink-0" /> : <ChevronDown className="size-4 text-slate-500 shrink-0" />}
                  </button>
                </div>
                {open && (
                  <div className="px-4 pb-4 border-t border-slate-100">
                    {detailLoading === t.table_name && !d ? (
                      <div className="flex justify-center py-6"><Loader2 className="size-5 animate-spin text-slate-400" /></div>
                    ) : d && (
                      <>
                        <TableNotes key={`${d.table_name}-${d.description}-${d.owner}-${d.tags.join()}`} detail={d}
                          onSaved={m => { setDetails(p => ({ ...p, [d.table_name]: { ...d, ...m } })); setTables(p => p.map(x => x.table_name === d.table_name ? { ...x, ...m } : x)); }} />
                        <div className="flex flex-wrap items-center gap-2 py-2 border-t border-slate-100">
                          <button onClick={() => regenerate(t.table_name)} disabled={regenFor === t.table_name}
                            className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-semibold text-violet-800 bg-violet-50 hover:bg-violet-100 rounded-lg disabled:opacity-50" title="Let the AI rewrite the descriptions it wrote before. Your own edits are kept.">
                            {regenFor === t.table_name ? <Loader2 className="size-3 animate-spin" /> : <Sparkles className="size-3" />} {regenFor === t.table_name ? 'Working…' : 'Describe with AI'}
                          </button>
                          {onAsk && <button onClick={() => onAsk(`Give me an overview of the ${t.table_name} table`)} className="flex items-center gap-1 px-2.5 py-1.5 text-xs font-semibold text-blue-800 bg-blue-50 hover:bg-blue-100 rounded-lg"><MessageSquare className="size-3" /> Ask about this table</button>}
                          <label className="ml-auto text-xs text-slate-700 flex items-center gap-1.5"><input type="checkbox" checked={onlyMissing} onChange={e => setOnlyMissing(e.target.checked)} /> Only columns without a description</label>
                        </div>
                        {cols.length === 0
                          ? <p className="text-sm text-slate-600 py-4 text-center italic">{onlyMissing ? 'Every column has a description.' : 'This table has no columns.'}</p>
                          : cols.map(c => <ColumnRow key={c.column_name} col={c} table={d.table_name} onSave={(col, desc) => saveColumn(d.table_name, col, desc)} onNavigate={onNavigate} />)}
                      </>
                    )}
                  </div>)}
              </div>);
          })}
        </div>)}

      <div className="bg-blue-50 border border-blue-200 rounded-2xl p-5 space-y-2">
        <h3 className="font-bold text-blue-900 text-sm flex items-center gap-2"><Sparkles className="size-4" /> How the catalog improves answers</h3>
        <ul className="text-sm text-blue-900/90 space-y-1 list-disc list-inside">
          <li>Vela reads your descriptions when a question touches a table, so it picks the right columns.</li>
          <li>Your own edits always win over AI text, and “Describe with AI” never overwrites them.</li>
          <li>Start with the tables you ask about most. A one-line note on each table already helps.</li>
        </ul>
      </div>
    </div>
  );
}
