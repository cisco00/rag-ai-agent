/**
 * DatabaseExplorer.tsx — Database Overview Dashboard (Phase 1)
 *
 * Shown after a successful DB connection. Provides:
 *  • Four stat cards: Tables · Views · Columns · Relationships
 *  • DB identity: name, engine, version, schemas
 *  • Table breakdown: top by columns, with/without relationships
 *  • Quick-nav to Table Explorer, ER Diagram, SQL Workspace
 *
 * Data comes entirely from GET /database/overview — no row scanning.
 */

import { useState, useEffect } from 'react';
import { api } from '../../lib/api';
import {
  Database,
  Table2,
  Columns,
  Link2,
  Eye,
  RefreshCw,
  ArrowRight,
  GitFork,
  LayoutGrid,
  Terminal,
  ChevronRight,
  Clock,
  Layers,
  AlertCircle,
  Loader2,
  CheckCircle2,
  Unlink,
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

interface Overview {
  db_name: string;
  db_type: string;
  server_version: string;
  schemas: string[];
  schema_count: number;
  table_count: number;
  view_count: number;
  column_count: number;
  relationship_count: number;
  tables: TableMeta[];
  top_by_columns: TableMeta[];
  tables_with_rels: string[];
  tables_without_rels: string[];
  synced_at: string;
}

interface Props {
  onNavigate: (view: string) => void;
}

// ── Helpers ────────────────────────────────────────────────────────────────────

const ENGINE_LABELS: Record<string, string> = {
  postgresql: 'PostgreSQL',
  mysql: 'MySQL',
  sqlite: 'SQLite',
  mssql: 'SQL Server',
};

function formatRows(n?: number | null): string {
  if (n == null || n < 0) return '—';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function timeAgo(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  const s = Math.floor(diff / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
}

// ── Stat Card ─────────────────────────────────────────────────────────────────

function StatCard({
  icon: Icon,
  label,
  value,
  color,
  onClick,
}: {
  icon: React.ElementType;
  label: string;
  value: number | string;
  color: string;
  onClick?: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={`group flex flex-col gap-2 p-5 bg-white rounded-2xl border border-gray-100 shadow-sm hover:shadow-md transition-all text-left w-full ${onClick ? 'cursor-pointer hover:border-gray-200' : 'cursor-default'}`}
    >
      <div className={`flex items-center justify-center w-10 h-10 rounded-xl ${color}`}>
        <Icon className="w-5 h-5" />
      </div>
      <div>
        <p className="text-2xl font-bold text-gray-900 tabular-nums">{value.toLocaleString()}</p>
        <p className="text-sm text-gray-500 mt-0.5">{label}</p>
      </div>
      {onClick && (
        <ChevronRight className="w-4 h-4 text-gray-300 group-hover:text-gray-500 transition-colors mt-auto ml-auto" />
      )}
    </button>
  );
}

// ── Quick Nav Button ───────────────────────────────────────────────────────────

function NavCard({
  icon: Icon,
  label,
  description,
  color,
  onClick,
}: {
  icon: React.ElementType;
  label: string;
  description: string;
  color: string;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className="group flex items-center gap-4 p-4 bg-white rounded-2xl border border-gray-100 shadow-sm hover:shadow-md hover:border-gray-200 transition-all text-left w-full"
    >
      <div className={`flex items-center justify-center w-10 h-10 rounded-xl shrink-0 ${color}`}>
        <Icon className="w-5 h-5" />
      </div>
      <div className="flex-1 min-w-0">
        <p className="font-semibold text-gray-900 text-sm">{label}</p>
        <p className="text-xs text-gray-500 mt-0.5 truncate">{description}</p>
      </div>
      <ArrowRight className="w-4 h-4 text-gray-300 group-hover:text-gray-600 group-hover:translate-x-0.5 transition-all shrink-0" />
    </button>
  );
}

// ── Table Row ─────────────────────────────────────────────────────────────────

function TableRow({ table }: { table: TableMeta }) {
  return (
    <div className="flex items-center gap-3 py-2.5 border-b border-gray-50 last:border-0">
      <Table2 className="w-3.5 h-3.5 text-gray-400 shrink-0" />
      <span className="flex-1 text-sm font-mono text-gray-800 truncate">{table.name}</span>
      <span className="text-xs text-gray-400 tabular-nums">{table.column_count} col{table.column_count !== 1 ? 's' : ''}</span>
      {table.estimated_rows != null && table.estimated_rows >= 0 && (
        <span className="text-xs text-gray-400 tabular-nums">{formatRows(table.estimated_rows)} rows</span>
      )}
      {table.fk_count > 0 && (
        <span className="text-xs text-blue-500 font-medium">{table.fk_count} rel{table.fk_count !== 1 ? 's' : ''}</span>
      )}
      {!table.has_pk && (
        <span className="text-xs text-amber-500 font-medium">no PK</span>
      )}
    </div>
  );
}

// ── Main Component ─────────────────────────────────────────────────────────────

export function DatabaseExplorer({ onNavigate }: Props) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [loading, setLoading]   = useState(true);
  const [error, setError]       = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = async (silent = false) => {
    if (!silent) setLoading(true);
    else setRefreshing(true);
    setError(null);
    try {
      const data = await api.get<Overview>('/database/overview');
      setOverview(data);
    } catch (e: any) {
      setError(e.message || 'Failed to load database overview.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  useEffect(() => { load(); }, []);

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center h-64 gap-3 text-gray-400">
        <Loader2 className="w-8 h-8 animate-spin" />
        <p className="text-sm">Inspecting database schema…</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-8 max-w-2xl mx-auto">
        <div className="flex items-start gap-3 p-5 bg-red-50 border border-red-200 rounded-2xl text-red-700">
          <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
          <div>
            <p className="font-semibold">Could not inspect database</p>
            <p className="text-sm mt-1">{error}</p>
            <button
              onClick={() => load()}
              className="mt-3 text-sm font-medium underline hover:no-underline"
            >
              Try again
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!overview) return null;

  const engineLabel = ENGINE_LABELS[overview.db_type] ?? overview.db_type;

  return (
    <div className="p-4 md:p-8 max-w-6xl mx-auto space-y-6">

      {/* ── Header ────────────────────────────────────────────────────── */}
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <div className="flex items-center gap-2 mb-1">
            <CheckCircle2 className="w-5 h-5 text-emerald-500" />
            <h1 className="text-2xl font-bold text-gray-900">Database Connected</h1>
          </div>
          <p className="text-sm text-gray-500 flex items-center gap-1.5">
            <span className="font-mono font-medium text-gray-700">{overview.db_name || 'unnamed'}</span>
            <span>·</span>
            <span>{engineLabel}</span>
            {overview.server_version && (
              <>
                <span>·</span>
                <span className="text-xs">{overview.server_version}</span>
              </>
            )}
          </p>
        </div>
        <button
          onClick={() => load(true)}
          disabled={refreshing}
          className="flex items-center gap-1.5 px-3 py-1.5 text-sm text-gray-500 hover:text-gray-800 border border-gray-200 rounded-lg hover:bg-gray-50 transition-colors disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {/* ── Stat Cards ────────────────────────────────────────────────── */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <StatCard
          icon={Table2}
          label="Tables"
          value={overview.table_count}
          color="bg-blue-50 text-blue-600"
          onClick={() => onNavigate('management')}
        />
        <StatCard
          icon={Eye}
          label="Views"
          value={overview.view_count}
          color="bg-purple-50 text-purple-600"
        />
        <StatCard
          icon={Columns}
          label="Columns"
          value={overview.column_count}
          color="bg-emerald-50 text-emerald-600"
        />
        <StatCard
          icon={Link2}
          label="Relationships"
          value={overview.relationship_count}
          color="bg-orange-50 text-orange-600"
          onClick={overview.relationship_count > 0 ? () => onNavigate('schema') : undefined}
        />
      </div>

      {/* ── Main grid ─────────────────────────────────────────────────── */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">

        {/* Left 2/3 — table breakdown */}
        <div className="lg:col-span-2 space-y-4">

          {/* Top tables by column count */}
          <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-5">
            <div className="flex items-center justify-between mb-4">
              <h2 className="font-semibold text-gray-900 flex items-center gap-2">
                <LayoutGrid className="w-4 h-4 text-gray-400" />
                Tables overview
              </h2>
              <button
                onClick={() => onNavigate('management')}
                className="text-xs text-blue-600 hover:underline flex items-center gap-1"
              >
                View all <ArrowRight className="w-3 h-3" />
              </button>
            </div>
            {overview.top_by_columns.length === 0 ? (
              <p className="text-sm text-gray-400">No tables found.</p>
            ) : (
              <div>
                {overview.top_by_columns.map(t => (
                  <TableRow key={`${t.schema}.${t.name}`} table={t} />
                ))}
              </div>
            )}
          </div>

          {/* Relationship summary */}
          {(overview.tables_with_rels.length > 0 || overview.tables_without_rels.length > 0) && (
            <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-5">
              <h2 className="font-semibold text-gray-900 flex items-center gap-2 mb-4">
                <GitFork className="w-4 h-4 text-gray-400" />
                Relationship summary
              </h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {overview.tables_with_rels.length > 0 && (
                  <div>
                    <p className="text-xs font-medium text-emerald-600 uppercase tracking-wide mb-2">
                      With relationships ({overview.tables_with_rels.length})
                    </p>
                    <div className="space-y-1">
                      {overview.tables_with_rels.map(name => (
                        <div key={name} className="flex items-center gap-2">
                          <Link2 className="w-3 h-3 text-emerald-400 shrink-0" />
                          <span className="text-sm font-mono text-gray-700 truncate">{name}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                {overview.tables_without_rels.length > 0 && (
                  <div>
                    <p className="text-xs font-medium text-gray-400 uppercase tracking-wide mb-2">
                      No relationships ({overview.tables_without_rels.length})
                    </p>
                    <div className="space-y-1">
                      {overview.tables_without_rels.map(name => (
                        <div key={name} className="flex items-center gap-2">
                          <Unlink className="w-3 h-3 text-gray-300 shrink-0" />
                          <span className="text-sm font-mono text-gray-500 truncate">{name}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Right 1/3 — info + quick nav */}
        <div className="space-y-4">

          {/* DB info */}
          <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-5 space-y-3">
            <h2 className="font-semibold text-gray-900 flex items-center gap-2">
              <Database className="w-4 h-4 text-gray-400" />
              Connection
            </h2>
            <InfoRow label="Engine" value={engineLabel} />
            <InfoRow label="Database" value={overview.db_name || '—'} mono />
            {overview.schemas.length > 0 && (
              <InfoRow label="Schemas" value={overview.schemas.slice(0, 4).join(', ')} />
            )}
            <div className="pt-2 border-t border-gray-50 flex items-center gap-1.5 text-xs text-gray-400">
              <Clock className="w-3 h-3" />
              Synced {timeAgo(overview.synced_at)}
            </div>
          </div>

          {/* Schema info */}
          {overview.schema_count > 1 && (
            <div className="bg-white rounded-2xl border border-gray-100 shadow-sm p-5">
              <h2 className="font-semibold text-gray-900 flex items-center gap-2 mb-3">
                <Layers className="w-4 h-4 text-gray-400" />
                Schemas
              </h2>
              <div className="flex flex-wrap gap-1.5">
                {overview.schemas.map(s => (
                  <span key={s} className="px-2 py-0.5 bg-gray-50 border border-gray-200 rounded-md text-xs font-mono text-gray-700">
                    {s}
                  </span>
                ))}
              </div>
            </div>
          )}

          {/* Quick navigation */}
          <div className="space-y-2">
            <p className="text-xs font-medium text-gray-400 uppercase tracking-wide px-1">Explore</p>
            <NavCard
              icon={Table2}
              label="Table Explorer"
              description="Browse tables, columns & constraints"
              color="bg-blue-50 text-blue-600"
              onClick={() => onNavigate('management')}
            />
            <NavCard
              icon={GitFork}
              label="ER Diagram"
              description="Visualise table relationships"
              color="bg-purple-50 text-purple-600"
              onClick={() => onNavigate('schema')}
            />
            <NavCard
              icon={Terminal}
              label="SQL Workspace"
              description="Query with SQL or plain English"
              color="bg-emerald-50 text-emerald-600"
              onClick={() => onNavigate('query')}
            />
          </div>
        </div>
      </div>
    </div>
  );
}

function InfoRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-start justify-between gap-2 text-sm">
      <span className="text-gray-400 shrink-0">{label}</span>
      <span className={`text-gray-800 text-right truncate ${mono ? 'font-mono text-xs' : ''}`}>{value}</span>
    </div>
  );
}
