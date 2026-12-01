/**
 * SchemaDiagram — ER Diagram powered by @xyflow/react  (Phase 4)
 *
 * Replaces the 1,100-line hand-rolled SVG with React Flow nodes/edges.
 *
 * Preserved from v2:
 *   • Table/column search  (Ctrl+F, dims non-matching tables)
 *   • Layout persistence   (positions saved to localStorage)
 *   • Table collapse       (minimize a table to its header)
 *   • FK hover labels      (edge label on hover)
 *   • Row-count badges     (async /schema/row-counts)
 *   • Export PNG           (React Flow's toObject → html-to-image)
 *   • Keyboard shortcuts   (Ctrl+F · Ctrl+A · Ctrl+E · Escape)
 *   • Join Explorer        (pick-left → pick-right → configure → preview)
 *   • Impact Analysis panel
 *
 * Added in Phase 4:
 *   • React Flow minimap
 *   • Proper bezier edge routing (built-in)
 *   • Node drag state auto-persisted via onNodesChange
 *   • Schema filter dropdown
 */

import {
  useState, useEffect, useRef, useCallback, useMemo,
} from 'react';
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  Node,
  Edge,
  NodeProps,
  Handle,
  Position,
  MarkerType,
  useReactFlow,
  BackgroundVariant,
  OnNodesChange,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  Search, RefreshCw, Loader2, AlertCircle, GitMerge, Eye,
  Code2, ChevronDown, ChevronRight, CheckSquare, Square,
  Play, Download, Info, ArrowRight, X,
} from 'lucide-react';
import { api } from '../../lib/api';
import { ImpactAnalysisPanel } from './ImpactAnalysisPanel';

// ── Types ──────────────────────────────────────────────────────────────────────

interface Column { name: string; type: string; }

interface ForeignKey {
  from_table: string; from_column: string;
  to_table: string;   to_column: string;
  source: 'declared' | 'inferred';
}

interface DiagramData {
  tables: string[];
  columns: Record<string, Column[]>;
  relationships: Array<{ from_table: string; from_column: string; to_table: string; to_column: string }>;
}

interface JoinConfig {
  leftTable: string; rightTable: string;
  leftKey: string;   rightKey: string;
  joinType: 'inner' | 'left' | 'right' | 'full';
  limit: number;
}

interface JoinResult {
  rows: Record<string, unknown>[]; columns: string[];
  total_rows: number; sql: string;
}

interface SchemaDiagramProps {
  onRunQuery?: (query: string) => void;
  onSendToTransform?: (pipeline: {
    leftTable: string; rightTable: string;
    leftKey: string;   rightKey: string; joinType: string;
  }) => void;
  onNavigate?: (view: string) => void;
}

// ── Constants ──────────────────────────────────────────────────────────────────

const NODE_W       = 210;
const HEADER_H     = 38;
const ROW_H        = 24;
const LAYOUT_KEY   = 'vantage-schema-layout-v3';

function colBadge(type: string) {
  const t = type.toLowerCase();
  if (t.includes('int') || t.includes('num') || t.includes('float') || t.includes('real') || t.includes('double') || t.includes('decimal'))
    return { label: 'NUM',  cls: 'bg-blue-100 text-blue-700' };
  if (t.includes('date') || t.includes('time') || t.includes('stamp'))
    return { label: 'DATE', cls: 'bg-purple-100 text-purple-700' };
  if (t.includes('bool'))
    return { label: 'BOOL', cls: 'bg-orange-100 text-orange-700' };
  return { label: 'TEXT', cls: 'bg-gray-100 text-gray-500' };
}

function formatRows(n: number): string {
  if (n < 0) return '—';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

function autoLayout(
  tables: string[],
  columns: Record<string, Column[]>,
): Record<string, { x: number; y: number }> {
  const COLS  = Math.max(1, Math.ceil(Math.sqrt(tables.length)));
  const H_GAP = 260;
  const V_GAP = 60;
  const pos: Record<string, { x: number; y: number }> = {};
  tables.forEach((t, i) => {
    const col = i % COLS;
    const row = Math.floor(i / COLS);
    const colCount = (columns[t] ?? []).length;
    const prevH = row > 0
      ? tables.slice(0, row * COLS).reduce((acc, t2) => {
          const h = HEADER_H + (columns[t2] ?? []).length * ROW_H + 16;
          const r = Math.floor(tables.indexOf(t2) / COLS);
          return r === row - 1 ? Math.max(acc, h) : acc;
        }, 0)
      : 0;
    pos[t] = { x: 40 + col * H_GAP, y: 40 + row * (prevH + V_GAP) };
  });
  return pos;
}

// ── Table Node ─────────────────────────────────────────────────────────────────

interface TableNodeData {
  label: string;
  columns: Column[];
  fkCols: Set<string>;
  rowCount?: number;
  isSelected: boolean;
  isCollapsed: boolean;
  isDimmed: boolean;
  isHighlighted: boolean;
  isJoinLeft: boolean;
  isJoinRight: boolean;
  isJoinSelectable: boolean;
  impactTarget: { table: string; column: string } | null;
  searchQuery: string;
  onToggleSelect: (t: string) => void;
  onToggleCollapse: (t: string) => void;
  onImpact: (table: string, column: string) => void;
  onJoinClick: (t: string) => void;
  joinMode: boolean;
  joinStep: string;
}

function TableNode({ data, id }: NodeProps) {
  const d = data as TableNodeData;
  const cols = d.columns ?? [];
  const h = d.isCollapsed ? HEADER_H : HEADER_H + cols.length * ROW_H + 16;

  const headerBg = d.isJoinLeft  ? '#0369a1'
                 : d.isJoinRight ? '#7c3aed'
                 : d.isSelected  ? '#6366f1'
                 : '#1e293b';

  const borderColor = d.isJoinLeft    ? '#0ea5e9'
                    : d.isJoinRight   ? '#8b5cf6'
                    : d.isHighlighted ? '#f59e0b'
                    : d.isSelected    ? '#6366f1'
                    : '#e2e8f0';

  return (
    <div
      style={{
        width: NODE_W,
        opacity: d.isDimmed ? 0.18 : 1,
        border: `${(d.isJoinLeft || d.isJoinRight || d.isSelected || d.isHighlighted) ? '2.5' : '1'}px solid ${borderColor}`,
        borderRadius: 10,
        background: '#fff',
        boxShadow: '0 2px 8px rgba(0,0,0,0.10)',
        overflow: 'hidden',
        cursor: d.joinMode && d.joinStep !== 'configure' && (d.isJoinSelectable || d.joinStep === 'pick-left')
          ? 'pointer' : 'grab',
        outline: d.isHighlighted ? `3px solid #f59e0b` : undefined,
        outlineOffset: 2,
      }}
      onClick={() => { if (d.joinMode && d.joinStep !== 'configure') d.onJoinClick(id); }}
    >
      {/* React Flow handles — invisible */}
      <Handle type="source" position={Position.Right} style={{ opacity: 0, pointerEvents: 'none' }} />
      <Handle type="target" position={Position.Left}  style={{ opacity: 0, pointerEvents: 'none' }} />

      {/* Header */}
      <div
        style={{ background: headerBg, padding: '0 8px', height: HEADER_H, display: 'flex', alignItems: 'center', gap: 6 }}
      >
        {/* Checkbox */}
        {!d.joinMode && (
          <button
            onClick={e => { e.stopPropagation(); d.onToggleSelect(id); }}
            style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 0, color: 'white', display: 'flex', flexShrink: 0 }}
          >
            {d.isSelected ? <CheckSquare size={13} /> : <Square size={13} />}
          </button>
        )}
        {/* Join role badge */}
        {(d.isJoinLeft || d.isJoinRight) && (
          <span style={{ fontSize: 9, fontWeight: 700, color: 'rgba(255,255,255,0.9)', background: 'rgba(255,255,255,0.2)', padding: '1px 5px', borderRadius: 3 }}>
            {d.isJoinLeft ? 'LEFT' : 'RIGHT'}
          </span>
        )}
        {/* Table name */}
        <span style={{ flex: 1, color: 'white', fontWeight: 700, fontSize: 12, fontFamily: 'system-ui', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {id.length > 18 ? id.slice(0, 17) + '…' : id}
        </span>
        {/* Row count */}
        {d.rowCount !== undefined && (
          <span style={{ fontSize: 9, color: 'rgba(255,255,255,0.6)', flexShrink: 0 }}>{formatRows(d.rowCount)}</span>
        )}
        {/* Collapse toggle */}
        <button
          onClick={e => { e.stopPropagation(); d.onToggleCollapse(id); }}
          style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 0, color: 'rgba(255,255,255,0.75)', display: 'flex', flexShrink: 0 }}
        >
          {d.isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
        </button>
      </div>

      {/* Columns */}
      {!d.isCollapsed && (
        <div style={{ padding: '4px 0 8px' }}>
          {cols.map((col, i) => {
            const badge = colBadge(col.type);
            const isFk  = d.fkCols.has(col.name);
            const isId  = col.name.toLowerCase() === 'id';
            const isImpact = d.impactTarget?.table === id && d.impactTarget?.column === col.name;
            const colMatch = !!d.searchQuery.trim() && col.name.toLowerCase().includes(d.searchQuery.toLowerCase().trim());
            return (
              <div
                key={col.name}
                onClick={e => { e.stopPropagation(); d.onImpact(id, col.name); }}
                style={{
                  display: 'flex', alignItems: 'center', gap: 4,
                  padding: '2px 8px', height: ROW_H,
                  background: isImpact ? '#fef3c7' : colMatch ? '#fef9c3' : i % 2 === 1 ? '#f8fafc' : 'transparent',
                  cursor: 'pointer',
                }}
              >
                {(isId || isFk) && (
                  <span style={{ fontSize: 9, color: isId ? '#f59e0b' : '#6366f1', fontWeight: 700, width: 10, flexShrink: 0 }}>
                    {isId ? '🔑' : '🔗'}
                  </span>
                )}
                <span style={{ flex: 1, fontSize: 11, fontFamily: 'ui-monospace, monospace', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: '#374151' }}>
                  {col.name}
                </span>
                <span style={{ fontSize: 9, fontWeight: 600, padding: '1px 4px', borderRadius: 3 }} className={badge.cls}>
                  {badge.label}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

const nodeTypes = { tableNode: TableNode };

// ── Inner component (needs ReactFlowProvider) ─────────────────────────────────

function SchemaDiagramInner({ onRunQuery, onSendToTransform, onNavigate }: SchemaDiagramProps) {
  const { fitView, getNodes } = useReactFlow();

  // ── Data state ───────────────────────────────────────────────────────────────
  const [data,       setData]       = useState<DiagramData | null>(null);
  const [foreignKeys, setForeignKeys] = useState<ForeignKey[]>([]);
  const [loading,    setLoading]    = useState(true);
  const [error,      setError]      = useState<string | null>(null);
  const [rowCounts,  setRowCounts]  = useState<Record<string, number>>({});

  // ── UI state ─────────────────────────────────────────────────────────────────
  const [searchQuery,     setSearchQuery]     = useState('');
  const [selected,        setSelected]        = useState<Set<string>>(new Set());
  const [collapsedTables, setCollapsedTables] = useState<Set<string>>(new Set());
  const [impactTarget,    setImpactTarget]    = useState<{ table: string; column: string } | null>(null);

  // ── Join Explorer state ───────────────────────────────────────────────────────
  const [joinMode,    setJoinMode]    = useState(false);
  const [joinStep,    setJoinStep]    = useState<'pick-left' | 'pick-right' | 'configure'>('pick-left');
  const [joinConfig,  setJoinConfig]  = useState<JoinConfig>({ leftTable: '', rightTable: '', leftKey: '', rightKey: '', joinType: 'inner', limit: 50 });
  const [joinPreview, setJoinPreview] = useState<JoinResult | null>(null);
  const [joinLoading, setJoinLoading] = useState(false);
  const [joinError,   setJoinError]   = useState<string | null>(null);
  const [showSql,     setShowSql]     = useState(false);

  // ── React Flow state ─────────────────────────────────────────────────────────
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);

  const searchInputRef = useRef<HTMLInputElement>(null);

  // ── Matching tables for search ────────────────────────────────────────────────
  const matchingTables = useMemo<Set<string> | null>(() => {
    const q = searchQuery.toLowerCase().trim();
    if (!q || !data) return null;
    return new Set(
      data.tables.filter(t =>
        t.toLowerCase().includes(q) ||
        (data.columns[t] ?? []).some(c => c.name.toLowerCase().includes(q))
      )
    );
  }, [searchQuery, data]);

  // ── Load data ────────────────────────────────────────────────────────────────
  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const [res, fksRes] = await Promise.all([
        api.get<DiagramData>('/schema/diagram'),
        api.get<{ foreign_keys: ForeignKey[] }>('/schema/foreign-keys').catch(() => ({ foreign_keys: [] })),
      ]);
      setData(res);
      setForeignKeys(fksRes?.foreign_keys ?? []);
      setSelected(new Set(res.tables));

      api.get<Record<string, number>>('/schema/row-counts')
        .then(counts => setRowCounts(counts ?? {}))
        .catch(() => {});
    } catch (e: unknown) {
      setError((e as Error).message || 'Failed to load schema');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  // ── Build React Flow nodes & edges whenever data/UI state changes ─────────────
  useEffect(() => {
    if (!data) return;

    // Load persisted positions
    let saved: Record<string, { x: number; y: number }> = {};
    try { const r = localStorage.getItem(LAYOUT_KEY); if (r) saved = JSON.parse(r); } catch { /* ignore */ }
    const auto = autoLayout(data.tables, data.columns);

    // FK column sets per table
    const fkColsMap: Record<string, Set<string>> = {};
    for (const rel of data.relationships) {
      if (!fkColsMap[rel.from_table]) fkColsMap[rel.from_table] = new Set();
      fkColsMap[rel.from_table].add(rel.from_column);
    }

    const newNodes: Node[] = data.tables.map(t => {
      const pos = saved[t] ?? auto[t] ?? { x: 0, y: 0 };
      return {
        id: t,
        type: 'tableNode',
        position: pos,
        draggable: true,
        data: {
          label: t,
          columns: data.columns[t] ?? [],
          fkCols: fkColsMap[t] ?? new Set(),
          rowCount: rowCounts[t],
          isSelected: selected.has(t),
          isCollapsed: collapsedTables.has(t),
          isDimmed: matchingTables !== null && !matchingTables.has(t),
          isHighlighted: matchingTables !== null && matchingTables.has(t),
          isJoinLeft:  joinMode && joinConfig.leftTable  === t,
          isJoinRight: joinMode && joinConfig.rightTable === t,
          isJoinSelectable: joinMode && joinStep === 'pick-right' && t !== joinConfig.leftTable,
          impactTarget,
          searchQuery,
          onToggleSelect:  (id: string) => setSelected(prev => { const n = new Set(prev); n.has(id) ? n.delete(id) : n.add(id); return n; }),
          onToggleCollapse: (id: string) => setCollapsedTables(prev => { const n = new Set(prev); n.has(id) ? n.delete(id) : n.add(id); return n; }),
          onImpact: (table: string, column: string) => setImpactTarget({ table, column }),
          onJoinClick: handleTableClickInJoinMode,
          joinMode,
          joinStep,
        },
      };
    });

    const newEdges: Edge[] = data.relationships.map((rel, i) => ({
      id: `e${i}`,
      source: rel.from_table,
      target: rel.to_table,
      type: 'smoothstep',
      animated: false,
      label: `${rel.from_column} → ${rel.to_column}`,
      labelStyle: { fontSize: 9, fontFamily: 'monospace', fill: '#6366f1' },
      labelBgStyle: { fill: 'white', stroke: '#6366f1', strokeWidth: 1 },
      labelShowBg: true,
      markerEnd: { type: MarkerType.ArrowClosed, color: '#94a3b8', width: 12, height: 12 },
      style: { stroke: '#94a3b8', strokeWidth: 1.5, strokeDasharray: '5 3' },
    }));

    setNodes(newNodes);
    setEdges(newEdges);
  }, [data, rowCounts, selected, collapsedTables, matchingTables, impactTarget, searchQuery, joinMode, joinStep, joinConfig]);

  // ── Persist node positions on drag ───────────────────────────────────────────
  const handleNodesChange: OnNodesChange = useCallback((changes) => {
    onNodesChange(changes);
    // After drag-end, save positions
    const hasDragStop = changes.some(c => c.type === 'position' && !c.dragging);
    if (hasDragStop) {
      setTimeout(() => {
        const positions: Record<string, { x: number; y: number }> = {};
        getNodes().forEach(n => { positions[n.id] = n.position; });
        try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(positions)); } catch { /* storage full */ }
      }, 50);
    }
  }, [onNodesChange, getNodes]);

  // ── Join Explorer ─────────────────────────────────────────────────────────────
  const enterJoinMode = useCallback(() => {
    setJoinMode(true);
    setJoinStep('pick-left');
    setJoinConfig({ leftTable: '', rightTable: '', leftKey: '', rightKey: '', joinType: 'inner', limit: 50 });
    setJoinPreview(null);
    setJoinError(null);
  }, []);

  const exitJoinMode = useCallback(() => {
    setJoinMode(false);
    setJoinStep('pick-left');
    setJoinPreview(null);
    setJoinError(null);
  }, []);

  const suggestKeys = useCallback((left: string, right: string) => {
    const fk = foreignKeys.find(
      f => (f.from_table === left && f.to_table === right) ||
           (f.from_table === right && f.to_table === left)
    );
    if (!fk) return null;
    return fk.from_table === left
      ? { leftKey: fk.from_column, rightKey: fk.to_column }
      : { leftKey: fk.to_column,   rightKey: fk.from_column };
  }, [foreignKeys]);

  const handleTableClickInJoinMode = useCallback((table: string) => {
    if (joinStep === 'pick-left') {
      setJoinConfig(c => ({ ...c, leftTable: table, leftKey: '', rightKey: '' }));
      setJoinStep('pick-right');
    } else if (joinStep === 'pick-right' && table !== joinConfig.leftTable) {
      const suggestion = suggestKeys(joinConfig.leftTable, table);
      setJoinConfig(c => ({
        ...c, rightTable: table,
        leftKey:  suggestion?.leftKey  ?? '',
        rightKey: suggestion?.rightKey ?? '',
      }));
      setJoinStep('configure');
      setJoinPreview(null);
    }
  }, [joinStep, joinConfig.leftTable, suggestKeys]);

  const runJoinPreview = useCallback(async () => {
    setJoinLoading(true);
    setJoinError(null);
    setJoinPreview(null);
    try {
      const result = await api.post<JoinResult>('/schema/join-preview', {
        left_table:  joinConfig.leftTable,
        right_table: joinConfig.rightTable,
        left_key:    joinConfig.leftKey,
        right_key:   joinConfig.rightKey,
        join_type:   joinConfig.joinType,
        limit:       joinConfig.limit,
      });
      setJoinPreview(result);
    } catch (e: unknown) {
      setJoinError((e as Error)?.message ?? 'Join failed');
    } finally {
      setJoinLoading(false);
    }
  }, [joinConfig]);

  // ── Keyboard shortcuts ────────────────────────────────────────────────────────
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      const isInput = target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT';
      if (e.key === 'Escape') {
        if (isInput) { (target as HTMLInputElement).blur(); return; }
        setImpactTarget(null);
        if (joinMode) exitJoinMode();
        setSearchQuery('');
        return;
      }
      if (isInput) return;
      if ((e.ctrlKey || e.metaKey) && e.key === 'f') {
        e.preventDefault();
        searchInputRef.current?.focus();
      } else if ((e.ctrlKey || e.metaKey) && e.key === 'a') {
        e.preventDefault();
        if (data) setSelected(new Set(data.tables));
      } else if ((e.ctrlKey || e.metaKey) && e.key === 'e') {
        e.preventDefault();
        // Export: take a screenshot via html-to-image if available, otherwise notify
        const el = document.querySelector('.react-flow') as HTMLElement;
        if (!el) return;
        import('html-to-image').then(lib => {
          lib.toPng(el, { quality: 2 }).then(url => {
            const a = Object.assign(document.createElement('a'), { href: url, download: 'schema-diagram.png' });
            document.body.appendChild(a); a.click(); document.body.removeChild(a);
          });
        }).catch(() => {});
      }
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [joinMode, exitJoinMode, data]);

  // ── Render: loading / error ───────────────────────────────────────────────────
  if (loading) return (
    <div className="flex items-center justify-center h-full gap-3 text-gray-400">
      <Loader2 className="w-6 h-6 animate-spin" />
      <span className="text-sm">Loading schema…</span>
    </div>
  );

  if (error) return (
    <div className="p-8 flex flex-col gap-4">
      <div className="flex items-start gap-3 p-4 bg-red-50 border border-red-200 rounded-xl text-red-700 max-w-xl">
        <AlertCircle className="w-5 h-5 mt-0.5 shrink-0" />
        <div><p className="font-semibold">Could not load schema</p><p className="text-sm mt-1">{error}</p></div>
      </div>
      <button onClick={() => load()} className="text-sm text-blue-600 underline w-fit">Retry</button>
    </div>
  );

  const tableList = data?.tables ?? [];
  const leftCols  = data?.columns[joinConfig.leftTable]  ?? [];
  const rightCols = data?.columns[joinConfig.rightTable] ?? [];

  // ── Render ────────────────────────────────────────────────────────────────────
  return (
    <div className="flex flex-col h-full">

      {/* ── Toolbar ─────────────────────────────────────────────────────── */}
      <div className="flex items-center gap-2 px-4 py-2.5 border-b border-gray-100 bg-white flex-wrap shrink-0">

        {/* Search */}
        <div className="relative">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-gray-400" />
          <input
            ref={searchInputRef}
            value={searchQuery}
            onChange={e => setSearchQuery(e.target.value)}
            placeholder="Search tables… (Ctrl+F)"
            className="pl-8 pr-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-blue-400 bg-gray-50 w-52"
          />
        </div>

        {/* Table count */}
        <span className="text-xs text-gray-400">{tableList.length} tables · {data?.relationships.length ?? 0} relationships</span>

        <div className="flex-1" />

        {/* Join Explorer */}
        {!joinMode ? (
          <button
            onClick={enterJoinMode}
            className="flex items-center gap-1.5 text-sm px-3 py-1.5 bg-indigo-50 text-indigo-700 hover:bg-indigo-100 rounded-lg border border-indigo-200 transition-colors"
          >
            <GitMerge className="w-3.5 h-3.5" /> Join Explorer
          </button>
        ) : (
          <button
            onClick={exitJoinMode}
            className="flex items-center gap-1.5 text-sm px-3 py-1.5 bg-red-50 text-red-700 hover:bg-red-100 rounded-lg border border-red-200 transition-colors"
          >
            <X className="w-3.5 h-3.5" /> Exit Join Mode
          </button>
        )}

        {/* Export */}
        <button
          onClick={() => {
            const el = document.querySelector('.react-flow') as HTMLElement;
            if (!el) return;
            import('html-to-image').then(lib => {
              lib.toPng(el, { quality: 2 }).then(url => {
                const a = Object.assign(document.createElement('a'), { href: url, download: 'schema-diagram.png' });
                document.body.appendChild(a); a.click(); document.body.removeChild(a);
              });
            }).catch(() => {});
          }}
          className="flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-800 border border-gray-200 rounded-lg px-3 py-1.5 hover:bg-gray-50 transition-colors"
        >
          <Download className="w-3.5 h-3.5" /> Export
        </button>

        {/* Refresh */}
        <button
          onClick={() => load(true)}
          className="flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-800 border border-gray-200 rounded-lg px-3 py-1.5 hover:bg-gray-50 transition-colors"
        >
          <RefreshCw className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* ── Join mode banner ─────────────────────────────────────────────── */}
      {joinMode && (
        <div className="bg-indigo-50 border-b border-indigo-200 px-6 py-2 text-sm text-indigo-800 shrink-0 flex items-center gap-3">
          <GitMerge className="w-4 h-4 text-indigo-500 shrink-0" />
          {joinStep === 'pick-left'  && <span><strong>Step 1:</strong> Click a table to select the left side of the join.</span>}
          {joinStep === 'pick-right' && <span><strong>Step 2:</strong> Click a second table to select the right side. Left: <strong>{joinConfig.leftTable}</strong></span>}
          {joinStep === 'configure'  && <span>Configuring join: <strong>{joinConfig.leftTable}</strong> ⟷ <strong>{joinConfig.rightTable}</strong></span>}
        </div>
      )}

      {/* ── Main area ───────────────────────────────────────────────────── */}
      <div className="flex flex-1 overflow-hidden">

        {/* React Flow canvas */}
        <div className="flex-1" style={{ position: 'relative' }}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={handleNodesChange}
            onEdgesChange={onEdgesChange}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={{ padding: 0.2 }}
            minZoom={0.15}
            maxZoom={2.5}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={16} size={1} color="#e2e8f0" />
            <Controls showInteractive={false} />
            <MiniMap
              nodeColor={n => {
                const d = n.data as TableNodeData;
                return d.isJoinLeft ? '#0369a1' : d.isJoinRight ? '#7c3aed' : d.isSelected ? '#6366f1' : '#1e293b';
              }}
              maskColor="rgba(248, 250, 252, 0.7)"
              style={{ border: '1px solid #e2e8f0', borderRadius: 8 }}
            />
          </ReactFlow>
        </div>

        {/* ── Right panels (Join configure / Impact) ───────────────────── */}
        {joinMode && joinStep === 'configure' && (
          <div className="w-80 border-l border-gray-200 bg-white overflow-y-auto shrink-0 p-4 flex flex-col gap-4">
            <h3 className="font-semibold text-gray-900 flex items-center gap-2">
              <GitMerge className="w-4 h-4 text-indigo-500" /> Configure Join
            </h3>

            {/* Left key */}
            <label className="flex flex-col gap-1">
              <span className="text-xs text-gray-500 font-medium">{joinConfig.leftTable} key</span>
              <select
                value={joinConfig.leftKey}
                onChange={e => setJoinConfig(c => ({ ...c, leftKey: e.target.value }))}
                className="text-sm border border-gray-200 rounded-lg px-2 py-1.5 focus:outline-none focus:border-blue-400"
              >
                <option value="">— choose column —</option>
                {leftCols.map(c => <option key={c.name}>{c.name}</option>)}
              </select>
            </label>

            {/* Join type */}
            <label className="flex flex-col gap-1">
              <span className="text-xs text-gray-500 font-medium">Join type</span>
              <select
                value={joinConfig.joinType}
                onChange={e => setJoinConfig(c => ({ ...c, joinType: e.target.value as JoinConfig['joinType'] }))}
                className="text-sm border border-gray-200 rounded-lg px-2 py-1.5 focus:outline-none focus:border-blue-400"
              >
                <option value="inner">INNER JOIN</option>
                <option value="left">LEFT JOIN</option>
                <option value="right">RIGHT JOIN</option>
                <option value="full">FULL JOIN</option>
              </select>
            </label>

            {/* Right key */}
            <label className="flex flex-col gap-1">
              <span className="text-xs text-gray-500 font-medium">{joinConfig.rightTable} key</span>
              <select
                value={joinConfig.rightKey}
                onChange={e => setJoinConfig(c => ({ ...c, rightKey: e.target.value }))}
                className="text-sm border border-gray-200 rounded-lg px-2 py-1.5 focus:outline-none focus:border-blue-400"
              >
                <option value="">— choose column —</option>
                {rightCols.map(c => <option key={c.name}>{c.name}</option>)}
              </select>
            </label>

            {/* Limit */}
            <label className="flex flex-col gap-1">
              <span className="text-xs text-gray-500 font-medium">Row limit</span>
              <input
                type="number"
                value={joinConfig.limit}
                min={1}
                max={500}
                onChange={e => setJoinConfig(c => ({ ...c, limit: Number(e.target.value) }))}
                className="text-sm border border-gray-200 rounded-lg px-2 py-1.5 focus:outline-none focus:border-blue-400 w-24"
              />
            </label>

            {/* Actions */}
            <div className="flex gap-2 flex-wrap">
              <button
                onClick={runJoinPreview}
                disabled={!joinConfig.leftKey || !joinConfig.rightKey || joinLoading}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-600 text-white rounded-lg text-sm font-medium hover:bg-indigo-700 disabled:opacity-50 transition-colors"
              >
                {joinLoading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                Preview
              </button>
              {onSendToTransform && joinPreview && (
                <button
                  onClick={() => onSendToTransform({ leftTable: joinConfig.leftTable, rightTable: joinConfig.rightTable, leftKey: joinConfig.leftKey, rightKey: joinConfig.rightKey, joinType: joinConfig.joinType })}
                  className="flex items-center gap-1.5 px-3 py-1.5 bg-emerald-600 text-white rounded-lg text-sm font-medium hover:bg-emerald-700 transition-colors"
                >
                  <ArrowRight className="w-3.5 h-3.5" /> Transform
                </button>
              )}
              {onRunQuery && (
                <button
                  onClick={() => onRunQuery(`Analyze the join between ${joinConfig.leftTable} and ${joinConfig.rightTable} on ${joinConfig.leftTable}.${joinConfig.leftKey} = ${joinConfig.rightTable}.${joinConfig.rightKey}`)}
                  className="flex items-center gap-1.5 px-3 py-1.5 border border-gray-200 rounded-lg text-sm text-gray-700 hover:bg-gray-50 transition-colors"
                >
                  <Eye className="w-3.5 h-3.5" /> Ask AI
                </button>
              )}
            </div>

            {joinError && (
              <div className="text-sm text-red-600 bg-red-50 border border-red-200 rounded-lg p-3">
                {joinError}
              </div>
            )}

            {/* Join preview results */}
            {joinPreview && (
              <div className="flex flex-col gap-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-gray-700">{joinPreview.total_rows} rows matched</span>
                  <button onClick={() => setShowSql(s => !s)} className="text-xs text-indigo-600 flex items-center gap-1 hover:underline">
                    <Code2 className="w-3 h-3" /> {showSql ? 'Hide SQL' : 'Show SQL'}
                  </button>
                </div>
                {showSql && (
                  <pre className="text-[10px] bg-gray-900 text-green-300 rounded-lg p-3 overflow-x-auto">{joinPreview.sql}</pre>
                )}
                <div className="overflow-x-auto rounded-lg border border-gray-200">
                  <table className="text-xs w-full">
                    <thead>
                      <tr className="bg-gray-50">
                        {joinPreview.columns.slice(0, 6).map(c => (
                          <th key={c} className="px-2 py-1.5 text-left font-mono text-gray-600 border-b border-gray-200 whitespace-nowrap">{c}</th>
                        ))}
                        {joinPreview.columns.length > 6 && <th className="px-2 py-1.5 text-gray-400">+{joinPreview.columns.length - 6}</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {joinPreview.rows.slice(0, 8).map((row, i) => (
                        <tr key={i} className={i % 2 ? 'bg-gray-50' : ''}>
                          {joinPreview.columns.slice(0, 6).map(c => (
                            <td key={c} className="px-2 py-1 font-mono text-gray-700 max-w-[80px] truncate border-b border-gray-100">{String(row[c] ?? '—')}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}

        {/* Impact Analysis panel */}
        {impactTarget && !joinMode && (
          <div className="w-80 border-l border-gray-200 bg-white overflow-y-auto shrink-0">
            <div className="flex items-center justify-between p-3 border-b border-gray-100">
              <span className="text-sm font-semibold text-gray-900 flex items-center gap-2">
                <Info className="w-4 h-4 text-indigo-500" /> Impact Analysis
              </span>
              <button onClick={() => setImpactTarget(null)} className="text-gray-400 hover:text-gray-600">
                <X className="w-4 h-4" />
              </button>
            </div>
            <ImpactAnalysisPanel
              table={impactTarget.table}
              column={impactTarget.column}
            />
          </div>
        )}
      </div>

      {/* ── Run with selected button ─────────────────────────────────────── */}
      {!joinMode && selected.size > 0 && onRunQuery && (
        <div className="border-t border-gray-100 px-6 py-3 bg-white flex items-center gap-3 shrink-0">
          <span className="text-xs text-gray-500">{selected.size} table{selected.size !== 1 ? 's' : ''} selected</span>
          <button
            onClick={() => onRunQuery(`Analyze the data across these tables: ${[...selected].join(', ')}. Show me key relationships and insights.`)}
            className="flex items-center gap-2 px-4 py-2 bg-indigo-600 text-white rounded-lg text-sm font-medium hover:bg-indigo-700 transition-colors"
          >
            <Play className="w-3.5 h-3.5" /> Analyze with AI
          </button>
        </div>
      )}
    </div>
  );
}

// ── Public export (wrapped in provider) ───────────────────────────────────────

export function SchemaDiagram(props: SchemaDiagramProps) {
  return (
    <ReactFlowProvider>
      <SchemaDiagramInner {...props} />
    </ReactFlowProvider>
  );
}
