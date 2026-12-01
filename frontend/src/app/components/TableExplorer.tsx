/**
 * TableExplorer.tsx — Interactive table & column explorer (Phase 2)
 *
 * Uses:
 *   GET /database/overview  — table list with column counts, FK counts, row estimates
 *   GET /schema/diagram     — column-level detail when a table is selected
 *   GET /schema/foreign-keys — declared FK relationships for the selected table
 *
 * Features:
 *   • Search by table name
 *   • Filter by schema / table vs. view
 *   • Sort by name | columns | estimated rows
 *   • Column detail panel: name, type, nullable, PK, FK, default, unique
 *   • Relationship panel: source → target with confirmed/inferred label
 */

import { useState, useEffect, useMemo } from 'react';
import { api } from '../../lib/api';
import {
  Table2, Search, SlidersHorizontal, ChevronDown, ChevronRight,
  RefreshCw, Loader2, AlertCircle, Key, Link2, Eye, Columns,
  ArrowUpDown, ArrowUp, ArrowDown, Info, Hash, CheckCircle2,
  XCircle, GitFork, Shield,
} from 'lucide-react';

// ── Types ──────────────────────────────────────────────────────────────────────

interface TableMeta {
  name: string;
  schema: string;
  type: 'table' | 'view';
  column_count: number;
  has_pk: boolean;
  fk_count: number;
  pk_columns: string[];
  estimated_rows?: number | null;
}

interface ColMeta {
  name: string;
  type: string;
}

interface FK {
  from_table: string;
  from_column: string;
  to_table: string;
  to_column: string;
  source: 'declared' | 'inferred';
}

type SortKey = 'name' | 'column_count' | 'estimated_rows';
type SortDir = 'asc' | 'desc';

// ── Helpers ────────────────────────────────────────────────────────────────────

function formatRows(n?: number | null): string {
  if (n == null || n < 0) return '—';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString();
}

function Badge({ children, color }: { children: React.ReactNode; color: string }) {
  return (
    <span className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wide ${color}`}>
      {children}
    </span>
  );
}

function SortButton({
  label, sortKey, current, dir, onClick,
}: {
  label: string; sortKey: SortKey; current: SortKey; dir: SortDir; onClick: () => void;
}) {
  const active = current === sortKey;
  return (
    <button
      onClick={onClick}
      className={`flex items-center gap-1 text-xs font-medium transition-colors ${active ? 'text-blue-600' : 'text-gray-400 hover:text-gray-700'}`}
    >
      {label}
      {active ? (dir === 'asc' ? <ArrowUp className="w-3 h-3" /> : <ArrowDown className="w-3 h-3" />) : <ArrowUpDown className="w-3 h-3 opacity-50" />}
    </button>
  );
}

// ── Column detail panel ────────────────────────────────────────────────────────

interface DetailColumn {
  name: string;
  type: string;
  nullable?: boolean;
  is_pk?: boolean;
  is_fk?: boolean;
  default?: string | null;
  unique?: boolean;
  autoincrement?: boolean;
}

function ColumnPanel({
  tableName, columns, fks, loading,
}: {
  tableName: string;
  columns: DetailColumn[];
  fks: FK[];
  loading: boolean;
}) {
  const tableFks = fks.filter(f => f.from_table === tableName || f.to_table === tableName);

  return (
    <div className="flex-1 overflow-y-auto">
      {loading ? (
        <div className="flex items-center justify-center h-32">
          <Loader2 className="w-5 h-5 animate-spin text-gray-400" />
        </div>
      ) : (
        <>
          {/* Columns */}
          <div className="p-4">
            <p className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-3 flex items-center gap-1.5">
              <Columns className="w-3.5 h-3.5" /> Columns ({columns.length})
            </p>
            <div className="space-y-1">
              {columns.map(col => (
                <div key={col.name} className="flex items-start gap-2 py-2 border-b border-gray-50 last:border-0">
                  <div className="flex flex-col gap-0.5 w-5 shrink-0 mt-0.5">
                    {col.is_pk && <Key className="w-3 h-3 text-amber-500" title="Primary key" />}
                    {col.is_fk && <Link2 className="w-3 h-3 text-blue-400" title="Foreign key" />}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-sm font-mono font-medium text-gray-800 truncate">{col.name}</span>
                      <span className="text-xs font-mono text-gray-400">{col.type}</span>
                    </div>
                    <div className="flex items-center gap-2 mt-0.5 flex-wrap">
                      {col.is_pk     && <Badge color="bg-amber-50 text-amber-700">PK</Badge>}
                      {col.is_fk     && <Badge color="bg-blue-50 text-blue-700">FK</Badge>}
                      {col.unique    && <Badge color="bg-purple-50 text-purple-700">Unique</Badge>}
                      {col.autoincrement && <Badge color="bg-gray-50 text-gray-600">Auto</Badge>}
                      {col.nullable === false && <Badge color="bg-red-50 text-red-600">Not null</Badge>}
                      {col.default != null && col.default !== '' && (
                        <span className="text-[10px] text-gray-400 font-mono">default: {String(col.default)}</span>
                      )}
                    </div>
                  </div>
                </div>
              ))}
              {columns.length === 0 && (
                <p className="text-sm text-gray-400 py-4 text-center">No column metadata available.</p>
              )}
            </div>
          </div>

          {/* Relationships */}
          {tableFks.length > 0 && (
            <div className="p-4 border-t border-gray-100">
              <p className="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-3 flex items-center gap-1.5">
                <GitFork className="w-3.5 h-3.5" /> Relationships ({tableFks.length})
              </p>
              <div className="space-y-2">
                {tableFks.map((fk, i) => (
                  <div key={i} className="text-xs bg-gray-50 rounded-lg p-2.5 flex items-center gap-2 flex-wrap">
                    <span className="font-mono text-gray-700">{fk.from_table}.{fk.from_column}</span>
                    <ChevronRight className="w-3 h-3 text-gray-400 shrink-0" />
                    <span className="font-mono text-gray-700">{fk.to_table}.{fk.to_column}</span>
                    <Badge color={fk.source === 'declared' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}>
                      {fk.source}
                    </Badge>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

// ── Main Component ─────────────────────────────────────────────────────────────

export function TableExplorer() {
  const [tables, setTables]           = useState<TableMeta[]>([]);
  const [schemas, setSchemas]         = useState<string[]>([]);
  const [loading, setLoading]         = useState(true);
  const [error, setError]             = useState<string | null>(null);

  const [search, setSearch]           = useState('');
  const [schemaFilter, setSchemaFilter] = useState('all');
  const [typeFilter, setTypeFilter]   = useState<'all' | 'table' | 'view'>('all');
  const [sortKey, setSortKey]         = useState<SortKey>('name');
  const [sortDir, setSortDir]         = useState<SortDir>('asc');

  const [selectedTable, setSelectedTable] = useState<string | null>(null);
  const [detailCols, setDetailCols]   = useState<DetailColumn[]>([]);
  const [allFks, setAllFks]           = useState<FK[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);

  // ── Load table list ──────────────────────────────────────────────────────────
  const loadTables = async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const ov = await api.get<{ tables: TableMeta[]; schemas: string[] }>('/database/overview');
      setTables(ov.tables ?? []);
      setSchemas(ov.schemas ?? []);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  // ── Load FK relationships (once) ─────────────────────────────────────────────
  const loadFks = async () => {
    try {
      const res = await api.get<{ foreign_keys: FK[] }>('/schema/foreign-keys');
      setAllFks(res.foreign_keys ?? []);
    } catch {
      // non-fatal
    }
  };

  useEffect(() => { loadTables(); loadFks(); }, []);

  // ── Load column detail for selected table ────────────────────────────────────
  useEffect(() => {
    if (!selectedTable) return;
    setDetailLoading(true);
    setDetailCols([]);
    api.get<{ tables: string[]; columns: Record<string, ColMeta[]> }>('/schema/diagram')
      .then(diag => {
        const cols = diag.columns?.[selectedTable] ?? [];
        // Enrich with FK/PK info
        const pkCols  = new Set(tables.find(t => t.name === selectedTable)?.pk_columns ?? []);
        const fkCols  = new Set(allFks.filter(f => f.from_table === selectedTable).map(f => f.from_column));
        setDetailCols(cols.map(c => ({
          ...c,
          is_pk: pkCols.has(c.name),
          is_fk: fkCols.has(c.name),
        })));
      })
      .catch(() => setDetailCols([]))
      .finally(() => setDetailLoading(false));
  }, [selectedTable, allFks]);

  // ── Sorted/filtered table list ───────────────────────────────────────────────
  const filtered = useMemo(() => {
    let list = tables;
    if (search.trim()) {
      const q = search.toLowerCase();
      list = list.filter(t => t.name.toLowerCase().includes(q));
    }
    if (schemaFilter !== 'all') {
      list = list.filter(t => t.schema === schemaFilter);
    }
    if (typeFilter !== 'all') {
      list = list.filter(t => t.type === typeFilter);
    }
    list = [...list].sort((a, b) => {
      let v = 0;
      if (sortKey === 'name') v = a.name.localeCompare(b.name);
      else if (sortKey === 'column_count') v = (a.column_count ?? 0) - (b.column_count ?? 0);
      else if (sortKey === 'estimated_rows') v = (a.estimated_rows ?? -1) - (b.estimated_rows ?? -1);
      return sortDir === 'asc' ? v : -v;
    });
    return list;
  }, [tables, search, schemaFilter, typeFilter, sortKey, sortDir]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) setSortDir(d => d === 'asc' ? 'desc' : 'asc');
    else { setSortKey(key); setSortDir('asc'); }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64 gap-3 text-gray-400">
        <Loader2 className="w-6 h-6 animate-spin" />
        <span className="text-sm">Loading schema…</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-8">
        <div className="flex items-start gap-3 p-4 bg-red-50 border border-red-200 rounded-xl text-red-700 max-w-xl">
          <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
          <div>
            <p className="font-semibold">Could not load schema</p>
            <p className="text-sm mt-1">{error}</p>
            <button onClick={() => loadTables()} className="text-sm underline mt-2">Retry</button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full">
      {/* ── Header ────────────────────────────────────────────────────── */}
      <div className="flex items-center justify-between gap-4 p-4 md:p-6 border-b border-gray-100 flex-wrap">
        <div>
          <h1 className="text-lg font-bold text-gray-900">Table Explorer</h1>
          <p className="text-sm text-gray-500">{tables.length} table{tables.length !== 1 ? 's' : ''} · select one to inspect columns</p>
        </div>
        <button
          onClick={() => loadTables(true)}
          className="flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-800 border border-gray-200 rounded-lg px-3 py-1.5 hover:bg-gray-50 transition-colors"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Refresh
        </button>
      </div>

      {/* ── Filters ───────────────────────────────────────────────────── */}
      <div className="flex items-center gap-2 px-4 md:px-6 py-3 border-b border-gray-100 flex-wrap">
        {/* Search */}
        <div className="relative flex-1 min-w-48 max-w-72">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-gray-400" />
          <input
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="Search tables…"
            className="w-full pl-8 pr-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-blue-400 bg-gray-50"
          />
        </div>

        {/* Schema filter */}
        {schemas.length > 1 && (
          <select
            value={schemaFilter}
            onChange={e => setSchemaFilter(e.target.value)}
            className="text-sm border border-gray-200 rounded-lg px-2 py-1.5 bg-gray-50 focus:outline-none focus:border-blue-400"
          >
            <option value="all">All schemas</option>
            {schemas.map(s => <option key={s} value={s}>{s}</option>)}
          </select>
        )}

        {/* Type filter */}
        <div className="flex items-center gap-1 p-0.5 bg-gray-100 rounded-lg">
          {(['all', 'table', 'view'] as const).map(t => (
            <button
              key={t}
              onClick={() => setTypeFilter(t)}
              className={`px-3 py-1 rounded-md text-xs font-medium transition-colors capitalize ${typeFilter === t ? 'bg-white shadow-sm text-gray-900' : 'text-gray-500 hover:text-gray-700'}`}
            >
              {t === 'all' ? 'All' : t === 'table' ? 'Tables' : 'Views'}
            </button>
          ))}
        </div>

        {/* Sort */}
        <div className="flex items-center gap-3 ml-auto text-xs text-gray-400">
          <SlidersHorizontal className="w-3.5 h-3.5" />
          <SortButton label="Name"    sortKey="name"           current={sortKey} dir={sortDir} onClick={() => toggleSort('name')} />
          <SortButton label="Columns" sortKey="column_count"   current={sortKey} dir={sortDir} onClick={() => toggleSort('column_count')} />
          <SortButton label="Rows"    sortKey="estimated_rows"  current={sortKey} dir={sortDir} onClick={() => toggleSort('estimated_rows')} />
        </div>
      </div>

      {/* ── Split: table list + detail panel ──────────────────────────── */}
      <div className="flex flex-1 overflow-hidden">

        {/* Table list */}
        <div className={`flex flex-col border-r border-gray-100 overflow-y-auto ${selectedTable ? 'w-80 shrink-0' : 'flex-1'}`}>
          {filtered.length === 0 ? (
            <div className="p-8 text-center text-sm text-gray-400">No tables match your filters.</div>
          ) : (
            filtered.map(t => {
              const active = selectedTable === t.name;
              return (
                <button
                  key={`${t.schema}.${t.name}`}
                  onClick={() => setSelectedTable(active ? null : t.name)}
                  className={`flex items-start gap-3 px-4 py-3 border-b border-gray-50 text-left transition-colors hover:bg-gray-50 ${active ? 'bg-blue-50 border-l-2 border-l-blue-500' : ''}`}
                >
                  {t.type === 'view'
                    ? <Eye className="w-4 h-4 text-purple-400 mt-0.5 shrink-0" />
                    : <Table2 className="w-4 h-4 text-blue-400 mt-0.5 shrink-0" />
                  }
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className={`text-sm font-mono font-medium truncate ${active ? 'text-blue-700' : 'text-gray-800'}`}>
                        {t.name}
                      </span>
                      {t.schema && t.schema !== 'public' && t.schema !== 'default' && (
                        <span className="text-[10px] text-gray-400 font-mono bg-gray-100 px-1 rounded">{t.schema}</span>
                      )}
                    </div>
                    <div className="flex items-center gap-3 mt-1 text-xs text-gray-400">
                      <span>{t.column_count} col{t.column_count !== 1 ? 's' : ''}</span>
                      {t.estimated_rows != null && t.estimated_rows >= 0 && (
                        <span>{formatRows(t.estimated_rows)} rows</span>
                      )}
                      {t.fk_count > 0 && (
                        <span className="text-blue-400">{t.fk_count} rel{t.fk_count !== 1 ? 's' : ''}</span>
                      )}
                      {!t.has_pk && t.type === 'table' && (
                        <span className="text-amber-500">no PK</span>
                      )}
                    </div>
                  </div>
                  <ChevronRight className={`w-4 h-4 shrink-0 mt-1 transition-transform ${active ? 'rotate-90 text-blue-500' : 'text-gray-300'}`} />
                </button>
              );
            })
          )}
        </div>

        {/* Detail panel */}
        {selectedTable && (
          <div className="flex-1 flex flex-col overflow-hidden bg-white">
            <div className="flex items-center gap-2 px-4 py-3 border-b border-gray-100 bg-gray-50">
              <Table2 className="w-4 h-4 text-blue-500" />
              <span className="font-mono font-semibold text-gray-900 text-sm">{selectedTable}</span>
              {tables.find(t => t.name === selectedTable)?.has_pk && (
                <Badge color="bg-amber-50 text-amber-700">PK</Badge>
              )}
              {tables.find(t => t.name === selectedTable)?.fk_count ? (
                <Badge color="bg-blue-50 text-blue-700">
                  {tables.find(t => t.name === selectedTable)!.fk_count} FK{tables.find(t => t.name === selectedTable)!.fk_count !== 1 ? 's' : ''}
                </Badge>
              ) : null}
              <button
                onClick={() => setSelectedTable(null)}
                className="ml-auto text-xs text-gray-400 hover:text-gray-600"
              >
                ✕
              </button>
            </div>
            <ColumnPanel
              tableName={selectedTable}
              columns={detailCols}
              fks={allFks}
              loading={detailLoading}
            />
          </div>
        )}
      </div>
    </div>
  );
}
