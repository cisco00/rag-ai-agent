import { useCallback, useEffect, useState } from 'react';
import { RefreshCcw } from 'lucide-react';
import { api } from '../../../lib/api';
import { Btn, Card, Empty, ErrorNote, Pill, errMsg, fmt, TabIntro } from './ui';

interface Issue { level: 'high' | 'medium' | 'low'; kind: string; column: string | null; message: string }
interface TableHealth { table: string; rows: number | null; score: number | null; issues: Issue[]; error?: string }

const TONE = { high: 'red', medium: 'amber', low: 'gray' } as const;

export function DataHealthTab() {
  const [data, setData] = useState<{ tables: TableHealth[]; overall_score: number | null } | null>(null);
  const [loading, setLoading] = useState(true); const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (refresh = false) => {
    setLoading(true); setError(null);
    try { setData(refresh ? await api.post('/data-health/refresh') : await api.get('/data-health')); }
    catch (e) { setError(errMsg(e)); } finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const tone = (s: number | null) => (s === null ? 'gray' : s >= 85 ? 'green' : s >= 60 ? 'amber' : 'red') as 'green' | 'amber' | 'red' | 'gray';

  return (
    <div className="space-y-4">
      <TabIntro id="health" />
      <Card>
        <div className="flex items-center justify-between gap-4">
          <div>
            <h3 className="font-semibold text-gray-900">Can you trust the numbers?</h3>
            <p className="text-sm text-gray-700 mt-1">Vela checks each table for empty columns, missing values, duplicates and stale data, and adds a short note to answers that rely on a table with problems.</p>
          </div>
          <div className="text-right shrink-0">
            {data?.overall_score !== null && data?.overall_score !== undefined && <p className="text-3xl font-bold text-gray-900">{data.overall_score}<span className="text-base font-normal text-gray-600">/100</span></p>}
            <Btn kind="ghost" onClick={() => load(true)} busy={loading}><RefreshCcw className="size-4" />Re-check</Btn>
          </div>
        </div>
      </Card>
      <ErrorNote message={error} />
      {loading && !data ? <p className="text-sm text-gray-600">Checking your tables…</p> : data && data.tables.length === 0 ? (
        <Card><Empty title="No tables yet" text="Import a file or connect a database to see its health here." /></Card>
      ) : data?.tables.map(t => (
        <Card key={t.table}>
          <div className="flex items-center gap-3 flex-wrap">
            <p className="font-medium text-gray-900">{t.table}</p>
            <span className="text-sm text-gray-700">{t.rows !== null ? `${fmt(t.rows, 0)} rows` : ''}</span>
            {t.score !== null && <Pill tone={tone(t.score)}>{t.score}/100</Pill>}
          </div>
          {t.error ? <p className="text-sm text-gray-700 mt-2">Could not be checked: {t.error}</p> :
            t.issues.length === 0 ? <p className="text-sm text-green-700 mt-2">No problems found.</p> : (
              <ul className="mt-2 space-y-1">
                {t.issues.map((i, k) => <li key={k} className="text-sm text-gray-900 flex gap-2"><Pill tone={TONE[i.level]}>{i.level}</Pill><span>{i.message}</span></li>)}
              </ul>
            )}
        </Card>
      ))}
    </div>
  );
}
