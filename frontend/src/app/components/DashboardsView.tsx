import { useState, useEffect, useRef, useCallback } from 'react';
import {
  LayoutDashboard, Plus, Trash2, Share2, ExternalLink, RefreshCw,
  X, Pin, Globe, EyeOff, FileText, Users, Maximize2, Minimize2,
  GripVertical, TrendingUp, CheckCircle2, Menu, PanelLeftClose,
  Code2, Copy, Check, History, Sparkles, Timer, Search,
} from 'lucide-react';
import { api } from '../../lib/api';
import { ChartDisplay } from './ChartDisplay';
import { CardComments, CommentBubble } from './CardComments';
import { DashboardVersionHistory } from './DashboardVersionHistory';
import { AiChartBuilderModal } from './AiChartBuilderModal';

interface Dashboard {
  id: number; name: string; description?: string; is_public: number;
  share_token?: string; created_at: string; updated_at: string;
  created_by: number; is_shared: number; role_id: string;
}
interface Card {
  id: number; dashboard_id: number; org_id: number;
  title?: string; query_text?: string; response_text?: string;
  visualization?: any; card_type: string;
  layout_x: number; layout_y: number; layout_w: number; layout_h: number;
  refresh_minutes?: number | null;
}

const REFRESH_OPTIONS = [
  { label: 'Off',    value: null },
  { label: '1 min',  value: 1 },
  { label: '5 min',  value: 5 },
  { label: '15 min', value: 15 },
  { label: '30 min', value: 30 },
  { label: '1 hour', value: 60 },
];

// ── Helpers ────────────────────────────────────────────────────────────────────

function parseViz(raw: any): any | null {
  if (!raw) return null;
  if (typeof raw === 'object') return raw;
  try { return JSON.parse(raw); } catch { return null; }
}

function isValidViz(viz: any): boolean {
  if (!viz || !viz.type || !viz.data) return false;
  const d = viz.data;
  // scatter: needs x + y arrays
  if (viz.type === 'scatter' || viz.type === 'scatter_plot') return !!(d.x?.length && d.y?.length);
  // multi-series: datasets array
  if (d.datasets?.length) return true;
  // standard: labels + values
  return !!(Array.isArray(d.labels) && Array.isArray(d.values) && d.labels.length > 0);
}

/**
 * Detect a KPI value in a short text response.
 * Returns { value, label } when the text looks like a single metric,
 * otherwise null (text should be rendered as prose).
 */
function detectKPI(text: string | undefined | null): { value: string; label: string } | null {
  if (!text || text.length > 120) return null;
  // Common patterns: "$1.2M", "1,234,567", "42.5%", "3.5x", "€480K"
  const numRe = /[\$£€¥]?[\d,]+(?:\.\d+)?[KMBTx%]?/i;
  const match = text.match(numRe);
  if (!match) return null;
  const value = match[0];
  if (value.length < 1) return null;
  const label = text.replace(value, '').replace(/^[\s:–—\-]+|[\s:–—\-]+$/g, '').trim();
  return { value, label };
}

// ── Component ─────────────────────────────────────────────────────────────────

export function DashboardsView({
  apiKey: _apiKey,
  user,
}: {
  apiKey: string;
  user?: { permissions?: string[]; id?: number; role?: string };
}) {
  const hasManageDashboards =
    Array.isArray(user?.permissions) && user.permissions.includes('MANAGE_DASHBOARDS');

  const [dashboards, setDashboards] = useState<Dashboard[]>([]);
  const [selected, setSelected] = useState<Dashboard | null>(null);
  const [cards, setCards] = useState<Card[]>([]);
  const [showCreate, setShowCreate] = useState(false);
  const [loading, setLoading] = useState(false);
  const [form, setForm] = useState({
    name: '', description: '', is_shared: false, role_id: user?.role || 'analyst',
  });
  const [confirmDeleteId, setConfirmDeleteId]         = useState<number | null>(null);
  const [confirmRemoveCardId, setConfirmRemoveCardId] = useState<number | null>(null);
  const [sidebarSearch, setSidebarSearch]             = useState('');
  const [savingRefresh, setSavingRefresh]             = useState<number | null>(null);

  // Inline card title editing
  const [editingTitle, setEditingTitle] = useState<{ id: number; value: string } | null>(null);

  // Add Note card modal
  const [showAddNote, setShowAddNote]   = useState(false);
  const [noteForm, setNoteForm]         = useState({ title: '', content: '' });
  const [savingNote, setSavingNote]     = useState(false);

  // Scheduled reports modal
  const [showSchedule, setShowSchedule]   = useState(false);
  const [scheduleForm, setScheduleForm]   = useState({ query: '', frequency: 'weekly', recipients: '' });
  const [scheduledReports, setScheduledReports] = useState<any[]>([]);
  const [savingSchedule, setSavingSchedule]     = useState(false);

  // Per-card refresh state
  const [refreshingCards, setRefreshingCards] = useState<Set<number>>(new Set());
  const [refreshAllProgress, setRefreshAllProgress] = useState<{ done: number; total: number } | null>(null);
  const [refreshedCards, setRefreshedCards] = useState<Set<number>>(new Set());

  // Comments state
  const [commentCardId, setCommentCardId] = useState<number | null>(null);
  const [commentCounts, setCommentCounts] = useState<Record<number, number>>({});

  // Version history panel
  const [showVersionHistory, setShowVersionHistory] = useState(false);

  // Mobile sidebar state
  const [sidebarOpen, setSidebarOpen] = useState(false);

  // AI Chart Builder modal
  const [showAiBuilder, setShowAiBuilder] = useState(false);

  // Embed modal state
  const [embedModal, setEmbedModal] = useState<{
    type: 'card' | 'dashboard';
    cardId?: number;
    cardTitle?: string;
  } | null>(null);
  const [embedUrl, setEmbedUrl]     = useState<string | null>(null);
  const [embedLoading, setEmbedLoading] = useState(false);
  const [copied, setCopied]         = useState(false);

  // Drag-to-reorder state
  const [dragId, setDragId] = useState<number | null>(null);
  const [dragOverId, setDragOverId] = useState<number | null>(null);
  const dragCounter = useRef(0);

  const ROLES = [
    'owner', 'admin', 'business_owner', 'product_manager',
    'operation_manager', 'analyst', 'sales_team', 'marketing_team', 'viewer',
  ];

  // ── Data fetching ────────────────────────────────────────────────────────────

  const fetchDashboards = async () => {
    try {
      const d = await api.get<{ dashboards: Dashboard[] }>('/dashboards');
      setDashboards(d.dashboards || []);
    } catch (e) { console.error(e); }
  };

  const fetchCards = async (id: number) => {
    try {
      const d = await api.get<{ dashboard: Dashboard; cards: Card[] }>(`/dashboards/${id}`);
      setSelected(d.dashboard);
      // Sort by layout position: row-major order (y first, then x)
      const sorted = (d.cards || []).slice().sort((a, b) =>
        a.layout_y !== b.layout_y ? a.layout_y - b.layout_y : a.layout_x - b.layout_x
      );
      setCards(sorted);
      // Fetch comment counts for all cards
      if (sorted.length > 0) {
        const cardIds = sorted.map(c => c.id).join(',');
        api.get<{ counts: Record<number, number> }>(`/dashboards/${id}/comment-counts?card_ids=${cardIds}`)
          .then(res => setCommentCounts(res.counts || {}))
          .catch(() => {});
      }
    } catch (e) { console.error(e); }
  };

  useEffect(() => { fetchDashboards(); }, []);
  useEffect(() => { if (showSchedule) fetchScheduledReports(); }, [showSchedule]);

  // ── CRUD ─────────────────────────────────────────────────────────────────────

  const handleCreate = async () => {
    if (!form.name.trim()) return;
    setLoading(true);
    try {
      await api.post('/dashboards', { ...form, is_shared: form.is_shared ? 1 : 0 });
      setShowCreate(false);
      setForm({ name: '', description: '', is_shared: false, role_id: user?.role || 'analyst' });
      fetchDashboards();
    } catch (e: any) { alert(e.message || 'Failed to create dashboard'); }
    setLoading(false);
  };

  const handleDelete = async (id: number) => {
    setConfirmDeleteId(id);
  };

  const confirmDeleteDashboard = async (id: number) => {
    setConfirmDeleteId(null);
    try {
      await api.delete(`/dashboards/${id}`);
      fetchDashboards();
      if (selected?.id === id) { setSelected(null); setCards([]); }
    } catch (e) { console.error(e); }
  };

  const handlePublish = async (id: number, isPublic: number) => {
    try {
      if (isPublic) {
        await api.post(`/dashboards/${id}/unpublish`);
      } else {
        await api.post<{ share_url: string }>(`/dashboards/${id}/publish`);
      }
      fetchDashboards();
      if (selected?.id === id) fetchCards(id);
    } catch (e) { console.error(e); }
  };

  // ── Per-card refresh ─────────────────────────────────────────────────────────

  const refreshOneCard = async (cardId: number): Promise<void> => {
    if (!selected) return;
    setRefreshingCards(prev => new Set(prev).add(cardId));
    try {
      await api.post(`/dashboards/${selected.id}/cards/${cardId}/refresh`);
      // Optimistically mark as refreshed; full reload happens after refresh-all finishes
      setRefreshedCards(prev => new Set(prev).add(cardId));
      setTimeout(() => setRefreshedCards(prev => { const n = new Set(prev); n.delete(cardId); return n; }), 2000);
    } catch (e) { console.error(e); }
    finally {
      setRefreshingCards(prev => { const n = new Set(prev); n.delete(cardId); return n; });
    }
  };

  const handleRefreshCard = async (cardId: number) => {
    await refreshOneCard(cardId);
    if (selected) fetchCards(selected.id);
  };

  const handleRefreshAll = async () => {
    if (!selected || cards.length === 0) return;
    setRefreshAllProgress({ done: 0, total: cards.length });
    // Run in parallel batches of 3 to avoid hammering the backend
    const batches: Card[][] = [];
    for (let i = 0; i < cards.length; i += 3) batches.push(cards.slice(i, i + 3));
    let done = 0;
    for (const batch of batches) {
      await Promise.all(batch.map(c => refreshOneCard(c.id)));
      done += batch.length;
      setRefreshAllProgress({ done, total: cards.length });
    }
    setRefreshAllProgress(null);
    fetchCards(selected.id);
  };

  // ── Card width toggle ─────────────────────────────────────────────────────────

  const handleToggleWidth = async (card: Card) => {
    if (!selected) return;
    const newW = card.layout_w > 6 ? 6 : 12;
    try {
      await api.patch(`/dashboards/${selected.id}/cards/${card.id}`, { layout_w: newW });
      setCards(prev => prev.map(c => c.id === card.id ? { ...c, layout_w: newW } : c));
    } catch (e) { console.error(e); }
  };

  const handleRemoveCard = (cardId: number) => {
    setConfirmRemoveCardId(cardId);
  };

  const confirmRemoveCard = async (cardId: number) => {
    setConfirmRemoveCardId(null);
    if (!selected) return;
    try {
      await api.delete(`/dashboards/${selected.id}/cards/${cardId}`);
      setCards(prev => prev.filter(c => c.id !== cardId));
    } catch (e) { console.error(e); }
  };

  // ── Inline title editing ─────────────────────────────────────────────────────

  const saveTitle = async (cardId: number, value: string) => {
    setEditingTitle(null);
    if (!selected || !value.trim()) return;
    try {
      await api.patch(`/dashboards/${selected.id}/cards/${cardId}`, { title: value.trim() });
      setCards(prev => prev.map((c: Card) => c.id === cardId ? { ...c, title: value.trim() } : c));
    } catch (e) { console.error(e); }
  };

  // ── Add Note card ─────────────────────────────────────────────────────────────

  const handleAddNote = async () => {
    if (!selected || !noteForm.title.trim()) return;
    setSavingNote(true);
    try {
      await api.post(`/dashboards/${selected.id}/cards`, {
        title: noteForm.title.trim(),
        response_text: noteForm.content.trim(),
        card_type: 'text',
        query_text: '',
        layout_x: 0,
        layout_y: cards.length,
        layout_w: 12,
        layout_h: 2,
      });
      setShowAddNote(false);
      setNoteForm({ title: '', content: '' });
      fetchCards(selected.id);
    } catch (e) { console.error(e); }
    finally { setSavingNote(false); }
  };

  // ── Scheduled reports ─────────────────────────────────────────────────────────

  const fetchScheduledReports = async () => {
    try {
      const data = await api.get<any[]>('/scheduled-reports');
      setScheduledReports(Array.isArray(data) ? data : []);
    } catch (e) { console.error(e); }
  };

  const handleSaveSchedule = async () => {
    if (!scheduleForm.query.trim() || !scheduleForm.recipients.trim()) return;
    setSavingSchedule(true);
    try {
      await api.post('/scheduled-reports', scheduleForm);
      setScheduleForm({ query: '', frequency: 'weekly', recipients: '' });
      fetchScheduledReports();
    } catch (e) { console.error(e); }
    finally { setSavingSchedule(false); }
  };

  const handleDeleteSchedule = async (id: number) => {
    try {
      await api.delete(`/scheduled-reports/${id}`);
      setScheduledReports(prev => prev.filter((r: any) => r.id !== id));
    } catch (e) { console.error(e); }
  };

  // ── Drag-to-reorder ──────────────────────────────────────────────────────────

  const handleDragStart = (e: React.DragEvent, id: number) => {
    setDragId(id);
    e.dataTransfer.effectAllowed = 'move';
    // Transparent ghost
    const ghost = document.createElement('div');
    ghost.style.position = 'absolute';
    ghost.style.top = '-9999px';
    document.body.appendChild(ghost);
    e.dataTransfer.setDragImage(ghost, 0, 0);
    setTimeout(() => document.body.removeChild(ghost), 0);
  };

  const handleDragEnter = (e: React.DragEvent, id: number) => {
    e.preventDefault();
    dragCounter.current += 1;
    setDragOverId(id);
  };

  const handleDragLeave = () => {
    dragCounter.current -= 1;
    if (dragCounter.current === 0) setDragOverId(null);
  };

  const handleDrop = async (e: React.DragEvent, targetId: number) => {
    e.preventDefault();
    dragCounter.current = 0;
    setDragOverId(null);
    if (!dragId || dragId === targetId || !selected) { setDragId(null); return; }

    const reordered = [...cards];
    const fromIdx = reordered.findIndex(c => c.id === dragId);
    const toIdx   = reordered.findIndex(c => c.id === targetId);
    const [moved] = reordered.splice(fromIdx, 1);
    reordered.splice(toIdx, 0, moved);

    // Reassign y positions to match new order
    const withPositions = reordered.map((c, i) => ({
      ...c,
      layout_y: i,
      layout_x: 0,
    }));
    setCards(withPositions);
    setDragId(null);

    try {
      await api.post(`/dashboards/${selected.id}/layout`, withPositions.map(c => ({
        id: c.id, layout_x: c.layout_x, layout_y: c.layout_y,
        layout_w: c.layout_w, layout_h: c.layout_h,
      })));
    } catch (e) {
      console.error(e);
      fetchCards(selected.id); // revert on error
    }
  };

  const handleDragEnd = () => { setDragId(null); setDragOverId(null); dragCounter.current = 0; };

  // ── Auto-refresh interval ────────────────────────────────────────────────────

  const handleSetRefresh = useCallback(async (card: Card, minutes: number | null) => {
    if (!selected) return;
    setSavingRefresh(card.id);
    try {
      await api.patch(`/dashboards/${selected.id}/cards/${card.id}`, { refresh_minutes: minutes });
      setCards(prev => prev.map(c => c.id === card.id ? { ...c, refresh_minutes: minutes } : c));
    } catch (e) { console.error(e); }
    finally { setSavingRefresh(null); }
  }, [selected]);

  // Fire auto-refresh for all cards that have refresh_minutes set
  useEffect(() => {
    if (!selected || cards.length === 0) return;
    const autoCards = cards.filter(c => c.refresh_minutes && c.refresh_minutes > 0);
    if (autoCards.length === 0) return;

    // Find shortest interval among active cards
    const minInterval = Math.min(...autoCards.map(c => c.refresh_minutes!)) * 60 * 1000;

    const timer = setInterval(async () => {
      for (const card of autoCards) {
        if (!card.refresh_minutes) continue;
        await refreshOneCard(card.id);
      }
      if (selected) fetchCards(selected.id);
    }, minInterval);

    return () => clearInterval(timer);
  }, [selected?.id, cards.map(c => `${c.id}:${c.refresh_minutes}`).join(',')]); // eslint-disable-line

  // ── Embed helpers ────────────────────────────────────────────────────────────

  const openEmbedCard = async (card: Card) => {
    if (!selected) return;
    setEmbedModal({ type: 'card', cardId: card.id, cardTitle: card.title || card.query_text });
    setEmbedUrl(null);
    setEmbedLoading(true);
    try {
      const r = await api.post<{ embed_url: string }>(
        `/dashboards/${selected.id}/cards/${card.id}/embed-token`
      );
      setEmbedUrl(r.embed_url);
    } catch (e: any) { alert(e.message || 'Could not generate embed token'); setEmbedModal(null); }
    setEmbedLoading(false);
  };

  const openEmbedDashboard = () => {
    if (!selected?.share_token) return;
    const base = (window as any).__VANTAGE_API_URL__?.replace('/api', '') ||
      (import.meta as any).env?.VITE_APP_URL ||
      window.location.origin;
    setEmbedModal({ type: 'dashboard' });
    setEmbedUrl(`${base}/embed/dashboard/${selected.share_token}`);
  };

  const copyEmbed = () => {
    if (!embedUrl) return;
    const snippet = `<iframe\n  src="${embedUrl}"\n  width="800"\n  height="500"\n  frameborder="0"\n  allowtransparency="true"\n></iframe>`;
    navigator.clipboard.writeText(snippet).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  const embedSnippet = embedUrl
    ? `<iframe\n  src="${embedUrl}"\n  width="800"\n  height="500"\n  frameborder="0"\n  allowtransparency="true"\n></iframe>`
    : '';

  // ── Derived share URL (non-ephemeral — computed from selected dashboard data) ─
  const shareUrl = selected?.is_public && selected?.share_token
    ? (() => {
        const base = (window as any).__VANTAGE_API_URL__?.replace('/api', '') ||
          (import.meta as any).env?.VITE_APP_URL ||
          window.location.origin;
        return `${base}/dashboards/shared/${selected.share_token}`;
      })()
    : null;

  // ── Render ───────────────────────────────────────────────────────────────────

  return (
    <div className="flex h-full overflow-hidden">
      {/* ── Mobile sidebar backdrop ── */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-20 bg-black/30 sm:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* ── Sidebar ── */}
      <aside className={[
        'flex flex-col bg-white border-r border-gray-200 shrink-0 z-30 transition-transform duration-200',
        'fixed inset-y-0 left-0 w-80 shadow-xl',
        'sm:relative sm:w-72 sm:translate-x-0 sm:shadow-none',
        sidebarOpen ? 'translate-x-0' : '-translate-x-full',
      ].join(' ')}>
        <div className="p-4 border-b border-gray-200 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <LayoutDashboard className="size-5 text-blue-600" />
            <h2 className="font-semibold text-gray-900">Dashboards</h2>
          </div>
          <div className="flex items-center gap-1">
            {hasManageDashboards && (
              <button
                onClick={() => setShowCreate(true)}
                className="p-1.5 text-blue-600 hover:bg-blue-50 rounded-lg"
                title="New dashboard"
              >
                <Plus className="size-4" />
              </button>
            )}
            {/* Close button — mobile only */}
            <button
              onClick={() => setSidebarOpen(false)}
              className="sm:hidden p-1.5 text-gray-400 hover:bg-gray-100 rounded-lg"
              title="Close sidebar"
            >
              <PanelLeftClose className="size-4" />
            </button>
          </div>
        </div>

        {showCreate && (
          <div className="p-4 border-b border-gray-200 bg-blue-50 space-y-2">
            <input
              value={form.name}
              onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
              placeholder="Dashboard name"
              className="w-full border border-gray-300 rounded-lg px-3 py-1.5 text-sm focus:ring-2 focus:ring-blue-500"
            />
            <input
              value={form.description}
              onChange={e => setForm(f => ({ ...f, description: e.target.value }))}
              placeholder="Description (optional)"
              className="w-full border border-gray-300 rounded-lg px-3 py-1.5 text-sm"
            />
            <div className="flex items-center gap-2">
              <input
                type="checkbox" id="is_shared" checked={form.is_shared}
                onChange={e => setForm(f => ({ ...f, is_shared: e.target.checked }))}
                className="rounded text-blue-600 focus:ring-blue-500 size-4"
              />
              <label htmlFor="is_shared" className="text-sm text-gray-700 font-medium">Share with role</label>
            </div>
            {(user?.role === 'admin' || user?.role === 'owner') && (
              <div>
                <label className="text-[10px] text-gray-400 uppercase font-bold mb-1 block">Target Role</label>
                <select
                  value={form.role_id}
                  onChange={e => setForm(f => ({ ...f, role_id: e.target.value }))}
                  className="w-full border border-gray-300 rounded-lg px-2 py-1 text-xs focus:ring-2 focus:ring-blue-500"
                >
                  {ROLES.map(r => <option key={r} value={r}>{r.replace('_', ' ')}</option>)}
                </select>
              </div>
            )}
            <div className="flex gap-2 pt-1">
              <button
                onClick={handleCreate}
                disabled={loading || !form.name}
                className="flex-1 py-1.5 bg-blue-600 text-white rounded-lg text-xs font-medium hover:bg-blue-700 disabled:opacity-50"
              >
                {loading ? '…' : 'Create'}
              </button>
              <button
                onClick={() => setShowCreate(false)}
                className="flex-1 py-1.5 border border-gray-300 rounded-lg text-xs hover:bg-gray-50"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Search */}
        {dashboards.length > 4 && (
          <div className="px-3 py-2 border-b border-gray-100">
            <div className="relative">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 size-3.5 text-gray-400" />
              <input
                value={sidebarSearch}
                onChange={e => setSidebarSearch(e.target.value)}
                placeholder="Search dashboards…"
                className="w-full pl-8 pr-3 py-1.5 text-xs bg-gray-50 border border-gray-200 rounded-lg focus:ring-2 focus:ring-blue-500 focus:outline-none"
              />
            </div>
          </div>
        )}

        <nav className="flex-1 overflow-y-auto p-2 space-y-1">
          {dashboards.length === 0 && (
            <p className="text-xs text-gray-400 text-center py-6">No dashboards yet</p>
          )}
          {dashboards.filter(d =>
            !sidebarSearch || d.name.toLowerCase().includes(sidebarSearch.toLowerCase())
          ).map(d => (
            <button
              key={d.id}
              onClick={() => { fetchCards(d.id); setSidebarOpen(false); }}
              className={`w-full text-left px-3 py-2.5 rounded-lg transition-colors group ${
                selected?.id === d.id ? 'bg-blue-50 text-blue-700' : 'hover:bg-gray-50 text-gray-700'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium truncate">{d.name}</span>
                <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                  {d.is_shared ? <Users className="size-3 text-blue-600" aria-label="Shared with role" /> : null}
                  {d.is_public ? <Globe className="size-3 text-green-600" aria-label="Publicly shared" /> : null}
                  {hasManageDashboards && d.created_by === user?.id && (
                    confirmDeleteId === d.id ? (
                      <div className="flex items-center gap-1" onClick={e => e.stopPropagation()}>
                        <button
                          onClick={() => confirmDeleteDashboard(d.id)}
                          className="px-1.5 py-0.5 text-[10px] font-bold bg-red-500 text-white rounded"
                        >Yes</button>
                        <button
                          onClick={() => setConfirmDeleteId(null)}
                          className="px-1.5 py-0.5 text-[10px] bg-gray-100 text-gray-600 rounded"
                        >No</button>
                      </div>
                    ) : (
                      <button
                        onClick={e => { e.stopPropagation(); handleDelete(d.id); }}
                        className="p-0.5 text-red-500 hover:bg-red-50 rounded"
                        title="Delete dashboard"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    )
                  )}
                </div>
              </div>
              {d.description && (
                <p className="text-xs text-gray-400 truncate mt-0.5">{d.description}</p>
              )}
              <p className="text-xs text-gray-300 mt-0.5">
                {new Date(d.updated_at).toLocaleDateString()}
              </p>
            </button>
          ))}
        </nav>
      </aside>

      {/* ── Main content ── */}
      <main className="flex-1 overflow-auto bg-gray-50 min-w-0">
        {/* Mobile top bar */}
        <div className="sm:hidden flex items-center gap-3 px-3 py-2.5 bg-white border-b border-gray-200 sticky top-0 z-10">
          <button
            onClick={() => setSidebarOpen(true)}
            className="p-2 -ml-1 text-gray-600 hover:bg-gray-100 rounded-lg transition-colors"
            title="Show dashboards"
          >
            <Menu className="size-5" />
          </button>
          <span className="font-semibold text-gray-900 text-sm truncate">
            {selected ? selected.name : 'Dashboards'}
          </span>
        </div>

        <div className="p-3 sm:p-6">
        {!selected ? (
          <div className="flex flex-col items-center justify-center h-[60vh] text-gray-400">
            <LayoutDashboard className="size-16 opacity-20 mb-4" />
            <p className="text-lg font-medium">Select a dashboard</p>
            <p className="text-sm mt-1 text-center px-4">Pin AI responses from the Query page using the 📌 button</p>
          </div>
        ) : (
          <div className="max-w-6xl mx-auto space-y-4">
            {/* ── Dashboard header ── */}
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h1 className="text-xl sm:text-2xl font-bold text-gray-900 truncate">{selected.name}</h1>
                {selected.description && (
                  <p className="text-sm text-gray-500 mt-0.5">{selected.description}</p>
                )}
                {cards.length > 0 && (
                  <p className="text-xs text-gray-400 mt-1">
                    {cards.length} card{cards.length !== 1 ? 's' : ''}
                    {hasManageDashboards && <span className="hidden sm:inline"> · drag to reorder · click ⤢ to resize</span>}
                  </p>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {/* AI Chart Builder */}
                <button
                  onClick={() => setShowAiBuilder(true)}
                  className="flex items-center gap-1.5 px-3 py-1.5 bg-violet-600 text-white rounded-lg text-sm font-semibold hover:bg-violet-700 transition-colors"
                  title="Build a chart with AI"
                >
                  <Sparkles className="size-3.5" />
                  <span className="hidden sm:inline">AI Builder</span>
                </button>
                {/* Add Note */}
                {hasManageDashboards && selected.created_by === user?.id && (
                  <button
                    onClick={() => setShowAddNote(true)}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-amber-50 text-amber-700 border border-amber-200 rounded-lg text-sm font-medium hover:bg-amber-100 transition-colors"
                    title="Add a text note card"
                  >
                    <FileText className="size-3.5" />
                    <span className="hidden sm:inline">Add Note</span>
                  </button>
                )}
                {/* Schedule Report */}
                {hasManageDashboards && (
                  <button
                    onClick={() => setShowSchedule(true)}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-gray-100 text-gray-700 rounded-lg text-sm font-medium hover:bg-gray-200 transition-colors"
                    title="Schedule email report"
                  >
                    <Timer className="size-3.5" />
                    <span className="hidden sm:inline">Schedule</span>
                  </button>
                )}
                {/* Refresh All */}
                <button
                  onClick={handleRefreshAll}
                  disabled={!!refreshAllProgress || cards.length === 0}
                  className="flex items-center gap-1.5 px-3 py-1.5 border border-gray-300 rounded-lg text-sm hover:bg-white text-gray-600 disabled:opacity-50 transition-colors"
                >
                  <RefreshCw className={`size-3.5 ${refreshAllProgress ? 'animate-spin' : ''}`} />
                  {refreshAllProgress
                    ? `${refreshAllProgress.done} / ${refreshAllProgress.total}`
                    : 'Refresh All'}
                </button>
                {/* Version history */}
                {hasManageDashboards && (
                  <button
                    onClick={() => setShowVersionHistory(v => !v)}
                    className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
                      showVersionHistory
                        ? 'bg-indigo-100 text-indigo-700'
                        : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
                    }`}
                    title="Version history"
                  >
                    <History className="size-4" />
                    <span className="hidden sm:inline">History</span>
                  </button>
                )}
                {/* Publish / Unpublish */}
                {hasManageDashboards && selected.created_by === user?.id && (
                  <button
                    onClick={() => handlePublish(selected.id, selected.is_public)}
                    className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
                      selected.is_public
                        ? 'bg-green-100 text-green-700 hover:bg-green-200'
                        : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
                    }`}
                  >
                    {selected.is_public
                      ? <><EyeOff className="size-4" />Unpublish</>
                      : <><Globe className="size-4" />Publish</>}
                  </button>
                )}
                {/* Embed Dashboard — only when published */}
                {hasManageDashboards && selected.is_public && selected.share_token && (
                  <button
                    onClick={openEmbedDashboard}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium bg-purple-50 text-purple-700 hover:bg-purple-100 transition-colors"
                    title="Get embed code for this dashboard"
                  >
                    <Code2 className="size-4" />
                    <span className="hidden sm:inline">Embed</span>
                  </button>
                )}
              </div>
            </div>

            {/* Share URL banner — always visible when dashboard is public */}
            {shareUrl && (
              <div className="bg-green-50 border border-green-200 rounded-xl p-3 flex items-center gap-2 flex-wrap">
                <Share2 className="size-4 text-green-600 shrink-0" />
                <span className="text-sm text-green-800 font-medium">Public link:</span>
                <a
                  href={shareUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="text-sm text-blue-600 underline flex items-center gap-1 truncate"
                >
                  {shareUrl}<ExternalLink className="size-3 shrink-0" />
                </a>
              </div>
            )}

            {/* ── Card grid ── */}
            {cards.length === 0 ? (
              <div className="text-center py-16 bg-white rounded-xl border-2 border-dashed border-gray-200 text-gray-400">
                <Pin className="size-10 mx-auto mb-3 opacity-30" />
                <p className="font-medium">No cards pinned yet</p>
                <p className="text-sm mt-1">
                  Use the{' '}
                  <span className="font-semibold text-purple-600">📌 Pin to Dashboard</span>{' '}
                  button on any AI response in the Query page.
                </p>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-5 items-start">
                {cards.map(card => {
                  const isNote   = card.card_type === 'text';
                  const viz      = parseViz(card.visualization);
                  const hasChart = !isNote && isValidViz(viz);
                  const kpi      = !hasChart && !isNote ? detectKPI(card.response_text) : null;
                  const isWide   = card.layout_w > 6;
                  const isRefreshing = refreshingCards.has(card.id);
                  const isRefreshed  = refreshedCards.has(card.id);
                  const isDragOver   = dragOverId === card.id && dragId !== card.id;

                  return (
                    <div
                      key={card.id}
                      draggable={hasManageDashboards}
                      onDragStart={e => handleDragStart(e, card.id)}
                      onDragEnter={e => handleDragEnter(e, card.id)}
                      onDragLeave={handleDragLeave}
                      onDragOver={e => e.preventDefault()}
                      onDrop={e => handleDrop(e, card.id)}
                      onDragEnd={handleDragEnd}
                      className={[
                        'rounded-2xl border shadow-sm overflow-hidden flex flex-col transition-all duration-200',
                        isNote ? 'bg-amber-50/60 border-l-4 border-l-amber-300' : 'bg-white',
                        isWide ? 'md:col-span-2' : '',
                        isDragOver ? 'border-blue-400 shadow-md ring-2 ring-blue-200 scale-[1.01]' : (isNote ? 'border-amber-200' : 'border-gray-200'),
                        dragId === card.id ? 'opacity-40' : 'opacity-100',
                      ].join(' ')}
                    >
                      {/* Card header */}
                      <div className="flex items-center justify-between px-4 py-2.5 border-b border-gray-100 bg-gray-50 gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          {/* Drag handle — desktop only */}
                          {hasManageDashboards && (
                            <GripVertical className="hidden sm:block size-4 text-gray-300 shrink-0 cursor-grab active:cursor-grabbing" />
                          )}
                          {hasChart
                            ? <div className="size-2 rounded-full bg-blue-500 shrink-0" />
                            : kpi
                              ? <TrendingUp className="size-3.5 text-emerald-500 shrink-0" />
                              : <FileText className="size-3.5 text-gray-400 shrink-0" />}
                          {hasManageDashboards && editingTitle?.id === card.id ? (
                            <input
                              autoFocus
                              value={editingTitle.value}
                              onChange={e => setEditingTitle({ id: card.id, value: e.target.value })}
                              onBlur={() => saveTitle(card.id, editingTitle.value)}
                              onKeyDown={e => {
                                if (e.key === 'Enter') saveTitle(card.id, editingTitle.value);
                                if (e.key === 'Escape') setEditingTitle(null);
                              }}
                              className="font-semibold text-gray-800 text-sm bg-white border border-blue-400 rounded px-1.5 py-0.5 focus:outline-none focus:ring-2 focus:ring-blue-400 min-w-0 flex-1"
                            />
                          ) : (
                            <h3
                              className={`font-semibold text-gray-800 text-sm truncate ${hasManageDashboards ? 'cursor-text hover:text-blue-600' : ''}`}
                              title={hasManageDashboards ? 'Click to rename' : undefined}
                              onClick={() => hasManageDashboards && setEditingTitle({ id: card.id, value: card.title || card.query_text || '' })}
                            >
                              {card.title || card.query_text || 'Untitled Card'}
                            </h3>
                          )}
                        </div>

                        <div className="flex items-center gap-1 shrink-0">
                          {/* Comments bubble */}
                          <CommentBubble
                            count={commentCounts[card.id] ?? 0}
                            onClick={() => setCommentCardId(commentCardId === card.id ? null : card.id)}
                          />
                          {/* Refresh */}
                          <button
                            onClick={() => handleRefreshCard(card.id)}
                            disabled={isRefreshing}
                            title="Refresh card"
                            className="p-2 sm:p-1.5 rounded-lg transition-colors text-blue-500 hover:bg-blue-50 disabled:opacity-50 min-w-[36px] min-h-[36px] sm:min-w-0 sm:min-h-0 flex items-center justify-center"
                          >
                            {isRefreshing
                              ? <RefreshCw className="size-4 sm:size-3.5 animate-spin" />
                              : isRefreshed
                                ? <CheckCircle2 className="size-4 sm:size-3.5 text-emerald-500" />
                                : <RefreshCw className="size-4 sm:size-3.5" />}
                          </button>
                          {/* Embed card */}
                          {hasManageDashboards && (
                            <button
                              onClick={() => openEmbedCard(card)}
                              title="Get embed code for this card"
                              className="p-2 sm:p-1.5 rounded-lg transition-colors text-purple-500 hover:bg-purple-50 min-w-[36px] min-h-[36px] sm:min-w-0 sm:min-h-0 flex items-center justify-center"
                            >
                              <Code2 className="size-4 sm:size-3.5" />
                            </button>
                          )}
                          {/* Auto-refresh interval — desktop only */}
                          {hasManageDashboards && (
                            <div className="hidden sm:flex items-center relative" title="Auto-refresh interval">
                              <Timer className={`absolute left-1.5 size-3 pointer-events-none ${card.refresh_minutes ? 'text-blue-500' : 'text-gray-400'}`} />
                              <select
                                value={card.refresh_minutes ?? ''}
                                disabled={savingRefresh === card.id}
                                onChange={e => handleSetRefresh(card, e.target.value ? Number(e.target.value) : null)}
                                className="pl-5 pr-1 py-1 text-[10px] bg-transparent border border-gray-200 rounded-lg text-gray-500 hover:border-blue-300 focus:outline-none focus:ring-1 focus:ring-blue-400 cursor-pointer appearance-none disabled:opacity-50"
                              >
                                {REFRESH_OPTIONS.map(o => (
                                  <option key={String(o.value)} value={o.value ?? ''}>{o.label}</option>
                                ))}
                              </select>
                            </div>
                          )}
                          {/* Expand / Collapse — desktop only */}
                          {hasManageDashboards && (
                            <button
                              onClick={() => handleToggleWidth(card)}
                              title={isWide ? 'Collapse to half width' : 'Expand to full width'}
                              className="hidden sm:flex p-1.5 rounded-lg transition-colors text-gray-400 hover:bg-gray-100 hover:text-gray-600 items-center justify-center"
                            >
                              {isWide
                                ? <Minimize2 className="size-3.5" />
                                : <Maximize2 className="size-3.5" />}
                            </button>
                          )}
                          {/* Remove */}
                          {hasManageDashboards && selected.created_by === user?.id && (
                            confirmRemoveCardId === card.id ? (
                              <div className="flex items-center gap-1">
                                <button
                                  onClick={() => confirmRemoveCard(card.id)}
                                  className="px-2 py-1 text-[10px] font-bold bg-red-500 text-white rounded-lg"
                                >Yes</button>
                                <button
                                  onClick={() => setConfirmRemoveCardId(null)}
                                  className="px-2 py-1 text-[10px] bg-gray-100 text-gray-600 rounded-lg"
                                >No</button>
                              </div>
                            ) : (
                              <button
                                onClick={() => handleRemoveCard(card.id)}
                                title="Remove card"
                                className="p-2 sm:p-1.5 rounded-lg transition-colors text-red-400 hover:bg-red-50 min-w-[36px] min-h-[36px] sm:min-w-0 sm:min-h-0 flex items-center justify-center"
                              >
                                <X className="size-4 sm:size-3.5" />
                              </button>
                            )
                          )}
                        </div>
                      </div>

                      {/* Note / text card */}
                      {isNote && (
                        <div className="px-5 py-4 flex-1 bg-amber-50/40">
                          {card.response_text ? (
                            <p className="text-sm text-gray-700 leading-relaxed whitespace-pre-wrap">
                              {card.response_text}
                            </p>
                          ) : (
                            <p className="text-xs italic text-gray-400">Empty note — click the title to rename.</p>
                          )}
                        </div>
                      )}

                      {/* KPI tile */}
                      {!isNote && kpi && (
                        <div className="flex flex-col items-center justify-center py-8 px-6 flex-1 bg-gradient-to-b from-white to-gray-50">
                          <span className="text-5xl font-black text-gray-900 tracking-tight leading-none">
                            {kpi.value}
                          </span>
                          {kpi.label && (
                            <span className="text-sm text-gray-500 mt-2 text-center">{kpi.label}</span>
                          )}
                        </div>
                      )}

                      {/* Chart */}
                      {!isNote && hasChart && (
                        <div className="px-4 pt-4">
                          <ChartDisplay visualization={viz} />
                        </div>
                      )}

                      {/* Analysis text (only when it's not a KPI and not a note) */}
                      {!isNote && card.response_text && !kpi && (
                        <div className={`px-5 py-4 flex-1 ${hasChart ? 'border-t border-gray-100 mt-3' : ''}`}>
                          <p className="text-[10px] font-bold text-gray-400 uppercase tracking-wider mb-2">Analysis</p>
                          <p className="text-sm text-gray-700 leading-relaxed whitespace-pre-wrap">
                            {card.response_text}
                          </p>
                        </div>
                      )}

                      {/* Empty state */}
                      {!isNote && !card.response_text && !hasChart && !kpi && (
                        <div className="px-5 py-8 text-center text-gray-400">
                          <p className="text-xs italic">No content — click Refresh to re-run the query.</p>
                        </div>
                      )}

                      {/* Refresh badge for cards with no query footer */}
                      {!card.query_text && card.refresh_minutes && (
                        <div className="px-4 py-1.5 bg-gray-50 border-t border-gray-100 flex justify-end">
                          <span className="flex items-center gap-1 text-[10px] text-blue-500 font-medium">
                            <Timer className="size-3" />
                            auto {card.refresh_minutes >= 60 ? '1h' : `${card.refresh_minutes}m`}
                          </span>
                        </div>
                      )}

                      {/* Footer: original query + refresh badge */}
                      {card.query_text && (
                        <div className="px-4 py-2 bg-gray-50 border-t border-gray-100 flex items-center justify-between gap-2">
                          <p className="text-xs text-gray-400 truncate">
                            <span className="font-medium">Q:</span> {card.query_text}
                          </p>
                          {card.refresh_minutes && (
                            <span className="shrink-0 flex items-center gap-1 text-[10px] text-blue-500 font-medium">
                              <Timer className="size-3" />
                              {card.refresh_minutes >= 60 ? '1h' : `${card.refresh_minutes}m`}
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
        </div>{/* /p-3 sm:p-6 */}
      </main>

      {/* ── Embed modal ── */}
      {embedModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div className="absolute inset-0 bg-black/40 backdrop-blur-sm" onClick={() => setEmbedModal(null)} />
          <div className="relative bg-white rounded-2xl shadow-2xl w-full max-w-lg p-6 space-y-4">
            {/* Header */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Code2 className="size-5 text-purple-600" />
                <h3 className="font-bold text-gray-900">
                  {embedModal.type === 'card'
                    ? `Embed Card${embedModal.cardTitle ? `: ${embedModal.cardTitle}` : ''}`
                    : `Embed Dashboard: ${selected?.name}`}
                </h3>
              </div>
              <button
                onClick={() => setEmbedModal(null)}
                className="p-1.5 text-gray-400 hover:bg-gray-100 rounded-lg"
              >
                <X className="size-4" />
              </button>
            </div>

            {/* Description */}
            <p className="text-sm text-gray-500">
              {embedModal.type === 'card'
                ? 'Paste this snippet anywhere to embed a single live card widget in your own site or app.'
                : 'Paste this snippet to embed the full published dashboard. The dashboard must remain published for the embed to work.'}
            </p>

            {/* Loading state */}
            {embedLoading && (
              <div className="flex items-center justify-center py-6 gap-2 text-gray-400">
                <RefreshCw className="size-5 animate-spin" />
                <span className="text-sm">Generating embed token…</span>
              </div>
            )}

            {/* Snippet */}
            {!embedLoading && embedUrl && (
              <>
                {/* Preview URL */}
                <div>
                  <p className="text-[10px] font-bold uppercase tracking-wider text-gray-400 mb-1">Embed URL</p>
                  <div className="flex items-center gap-2 bg-gray-50 border border-gray-200 rounded-lg px-3 py-2">
                    <span className="text-xs text-gray-600 font-mono truncate flex-1">{embedUrl}</span>
                    <a
                      href={embedUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="text-blue-600 hover:text-blue-800 shrink-0"
                      title="Open in new tab"
                    >
                      <ExternalLink className="size-3.5" />
                    </a>
                  </div>
                </div>

                {/* Theme toggle hint */}
                <p className="text-xs text-gray-400">
                  Append <code className="bg-gray-100 px-1 rounded">?theme=dark</code> to the URL for dark mode.
                </p>

                {/* iframe snippet */}
                <div>
                  <p className="text-[10px] font-bold uppercase tracking-wider text-gray-400 mb-1">HTML Snippet</p>
                  <div className="relative">
                    <pre className="bg-gray-900 text-green-300 text-xs rounded-xl p-4 overflow-x-auto leading-relaxed font-mono whitespace-pre">
                      {embedSnippet}
                    </pre>
                    <button
                      onClick={copyEmbed}
                      className="absolute top-2 right-2 flex items-center gap-1 px-2 py-1 bg-white/10 hover:bg-white/20 text-white text-xs rounded-lg transition-colors"
                    >
                      {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
                      {copied ? 'Copied!' : 'Copy'}
                    </button>
                  </div>
                </div>

                {/* Dimensions hint */}
                <p className="text-xs text-gray-400">
                  Adjust <code className="bg-gray-100 px-1 rounded">width</code> and{' '}
                  <code className="bg-gray-100 px-1 rounded">height</code> to fit your layout.
                  Use <code className="bg-gray-100 px-1 rounded">width="100%"</code> for responsive embeds.
                </p>
              </>
            )}
          </div>
        </div>
      )}

      {/* Slide-out comments panel */}
      {commentCardId !== null && selected && (
        <div className="fixed inset-y-0 right-0 z-40 flex">
          <div className="fixed inset-0 bg-black/20" onClick={() => setCommentCardId(null)} />
          <div className="relative ml-auto w-full sm:w-80 bg-white shadow-2xl border-l border-gray-200 flex flex-col">
            <CardComments
              dashboardId={selected.id}
              cardId={commentCardId}
              cardTitle={cards.find(c => c.id === commentCardId)?.title || cards.find(c => c.id === commentCardId)?.query_text}
              currentUser={user as any}
              onClose={() => setCommentCardId(null)}
            />
          </div>
        </div>
      )}

      {/* Version history panel */}
      {showVersionHistory && selected && (
        <DashboardVersionHistory
          dashboardId={selected.id}
          onClose={() => setShowVersionHistory(false)}
          onRestored={(dash, restoredCards) => {
            setDashboards(prev =>
              prev.map(d => d.id === dash.id ? { ...d, ...dash } : d)
            );
            setSelected((prev: any) => prev ? { ...prev, ...dash } : prev);
            setCards(restoredCards);
          }}
        />
      )}

      {/* AI Chart Builder modal */}
      {showAiBuilder && (
        <AiChartBuilderModal
          dashboards={dashboards.map(d => ({ id: d.id, name: d.name }))}
          onClose={() => setShowAiBuilder(false)}
          onCardAdded={(dashId) => {
            setShowAiBuilder(false);
            if (selected?.id === dashId) fetchCards(dashId);
          }}
        />
      )}

      {/* ── Add Note modal ── */}
      {showAddNote && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div className="absolute inset-0 bg-black/40 backdrop-blur-sm" onClick={() => setShowAddNote(false)} />
          <div className="relative bg-white rounded-2xl shadow-2xl w-full max-w-md p-6 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <FileText className="size-5 text-amber-500" />
                <h3 className="font-bold text-gray-900">Add Note Card</h3>
              </div>
              <button onClick={() => setShowAddNote(false)} className="p-1.5 text-gray-400 hover:bg-gray-100 rounded-lg">
                <X className="size-4" />
              </button>
            </div>
            <div className="space-y-3">
              <div>
                <label className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1 block">Title</label>
                <input
                  autoFocus
                  value={noteForm.title}
                  onChange={e => setNoteForm(f => ({ ...f, title: e.target.value }))}
                  placeholder="e.g. Key Takeaways"
                  className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-amber-400 focus:outline-none"
                />
              </div>
              <div>
                <label className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1 block">Content</label>
                <textarea
                  rows={5}
                  value={noteForm.content}
                  onChange={e => setNoteForm(f => ({ ...f, content: e.target.value }))}
                  placeholder="Write your note here…"
                  className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-amber-400 focus:outline-none resize-none"
                />
              </div>
            </div>
            <div className="flex gap-2 pt-1">
              <button
                onClick={handleAddNote}
                disabled={savingNote || !noteForm.title.trim()}
                className="flex-1 py-2 bg-amber-500 text-white rounded-lg text-sm font-semibold hover:bg-amber-600 disabled:opacity-50 transition-colors"
              >
                {savingNote ? 'Adding…' : 'Add Note'}
              </button>
              <button
                onClick={() => setShowAddNote(false)}
                className="flex-1 py-2 border border-gray-300 rounded-lg text-sm hover:bg-gray-50"
              >Cancel</button>
            </div>
          </div>
        </div>
      )}

      {/* ── Schedule Report modal ── */}
      {showSchedule && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div className="absolute inset-0 bg-black/40 backdrop-blur-sm" onClick={() => setShowSchedule(false)} />
          <div className="relative bg-white rounded-2xl shadow-2xl w-full max-w-lg p-6 space-y-4 max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Timer className="size-5 text-blue-600" />
                <h3 className="font-bold text-gray-900">Scheduled Email Reports</h3>
              </div>
              <button onClick={() => setShowSchedule(false)} className="p-1.5 text-gray-400 hover:bg-gray-100 rounded-lg">
                <X className="size-4" />
              </button>
            </div>

            {/* New schedule form */}
            <div className="space-y-3 bg-gray-50 rounded-xl p-4">
              <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide">New Report</p>
              <div>
                <label className="text-xs text-gray-500 mb-1 block">Query / description to include</label>
                <textarea
                  rows={2}
                  value={scheduleForm.query}
                  onChange={e => setScheduleForm(f => ({ ...f, query: e.target.value }))}
                  placeholder="e.g. Weekly revenue summary with top 5 products"
                  className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-blue-400 focus:outline-none resize-none"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="text-xs text-gray-500 mb-1 block">Frequency</label>
                  <select
                    value={scheduleForm.frequency}
                    onChange={e => setScheduleForm(f => ({ ...f, frequency: e.target.value }))}
                    className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-blue-400 focus:outline-none"
                  >
                    <option value="daily">Daily</option>
                    <option value="weekly">Weekly</option>
                    <option value="biweekly">Bi-weekly</option>
                    <option value="monthly">Monthly</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs text-gray-500 mb-1 block">Recipients (comma-separated)</label>
                  <input
                    value={scheduleForm.recipients}
                    onChange={e => setScheduleForm(f => ({ ...f, recipients: e.target.value }))}
                    placeholder="alice@co.com, bob@co.com"
                    className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-blue-400 focus:outline-none"
                  />
                </div>
              </div>
              <button
                onClick={handleSaveSchedule}
                disabled={savingSchedule || !scheduleForm.query.trim() || !scheduleForm.recipients.trim()}
                className="w-full py-2 bg-blue-600 text-white rounded-lg text-sm font-semibold hover:bg-blue-700 disabled:opacity-50 transition-colors"
              >
                {savingSchedule ? 'Scheduling…' : 'Schedule Report'}
              </button>
            </div>

            {/* Existing schedules */}
            {scheduledReports.length > 0 && (
              <div className="space-y-2">
                <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide">Active Schedules</p>
                {scheduledReports.map((r: any) => (
                  <div key={r.id} className="flex items-start justify-between gap-2 p-3 bg-white border border-gray-200 rounded-xl">
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-gray-800 truncate">{r.query}</p>
                      <p className="text-xs text-gray-400 mt-0.5">
                        {r.frequency} · {r.recipients}
                      </p>
                      <p className="text-xs text-gray-300 mt-0.5">
                        Next: {new Date(r.next_run_at).toLocaleString()}
                      </p>
                    </div>
                    <button
                      onClick={() => handleDeleteSchedule(r.id)}
                      className="p-1.5 text-red-400 hover:bg-red-50 rounded-lg shrink-0"
                      title="Delete schedule"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
