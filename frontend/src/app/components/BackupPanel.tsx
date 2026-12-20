/** Desktop only: back up the app's own data (history, goals, glossary, catalog notes, settings). */
import { useCallback, useEffect, useState } from 'react';
import { DatabaseBackup, Download, Loader2, RefreshCw, CheckCircle2, AlertCircle } from 'lucide-react';
import { api } from '../../lib/api';

interface Backup { name: string; bytes: number; created: string }

const size = (n: number) => n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;

export function BackupPanel() {
  const [list, setList] = useState<Backup[]>([]);
  const [folder, setFolder] = useState('');
  const [keep, setKeep] = useState(7);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await api.get<{ folder: string; keep: number; backups: Backup[] }>('/api/desktop/backups');
      setList(r.backups); setFolder(r.folder); setKeep(r.keep);
    } catch (e: any) { setMsg({ ok: false, text: e?.message || 'Could not load backups.' }); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const backupNow = async () => {
    setBusy(true); setMsg(null);
    try { await api.post('/api/desktop/backup', {}); setMsg({ ok: true, text: 'Backup saved.' }); await load(); }
    catch (e: any) { setMsg({ ok: false, text: e?.message || 'The backup failed.' }); }
    finally { setBusy(false); }
  };

  return (
    <div className="p-6 max-w-3xl mx-auto space-y-5">
      <div className="flex items-start gap-4">
        <div className="p-3 bg-blue-50 rounded-2xl"><DatabaseBackup className="size-7 text-blue-600" /></div>
        <div>
          <h1 className="text-2xl font-black text-gray-900">Back up my data</h1>
          <p className="text-sm text-gray-700 mt-1 max-w-xl">
            Vela keeps your goals, glossary, decisions, history and settings on this computer. A copy is saved automatically
            every day (the last {keep} are kept). You can also save one now, or copy a file somewhere safe.
          </p>
        </div>
      </div>
      {msg && <div role="status" className={`flex items-center gap-2 p-3 rounded-xl border text-sm ${msg.ok ? 'bg-emerald-50 border-emerald-200 text-emerald-900' : 'bg-red-50 border-red-200 text-red-800'}`}>
        {msg.ok ? <CheckCircle2 className="size-4" /> : <AlertCircle className="size-4" />}{msg.text}</div>}
      <div className="flex gap-2">
        <button onClick={backupNow} disabled={busy} className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-sm font-medium disabled:opacity-60">
          {busy ? <Loader2 className="size-4 animate-spin" /> : <DatabaseBackup className="size-4" />} Back up now
        </button>
        <button onClick={load} aria-label="Refresh" className="p-2 border border-gray-300 rounded-xl text-gray-700 hover:bg-gray-50"><RefreshCw className="size-4" /></button>
      </div>
      <div className="bg-white border border-gray-200 rounded-2xl divide-y divide-gray-100">
        {list.length === 0 && <p className="p-5 text-sm text-gray-600">No backups yet. The first one is made within the first hour, or press "Back up now".</p>}
        {list.map(b => (
          <div key={b.name} className="flex items-center gap-3 p-4">
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-gray-900">{new Date(b.created).toLocaleString()}</p>
              <p className="text-xs text-gray-600">{size(b.bytes)}</p>
            </div>
            <a href={api.resolveUrl(`/api/desktop/backups/${b.name}`)} download={b.name}
               className="flex items-center gap-1.5 text-sm font-medium text-blue-700 hover:underline"><Download className="size-4" /> Download</a>
          </div>))}
      </div>
      {folder && <p className="text-xs text-gray-600 break-all">Saved in: <span className="font-mono">{folder}</span></p>}
      <p className="text-xs text-gray-600">To restore, close Vela, replace the app's data file with a backup (see docs/DATABASE.md), and start it again.</p>
    </div>
  );
}
