import { useCallback, useEffect, useState } from 'react';
import { Trash2, Pencil } from 'lucide-react';
import { api } from '../../../lib/api';
import { Btn, Card, Empty, ErrorNote, Field, errMsg, inputCls, TabIntro } from './ui';
import { Draft, TableSelect, TechDetails, useSchema } from './plain';

interface Term { id: number; term: string; definition: string; sql_expression: string | null; synonyms: string[]; created_by: string | null }

export function GlossaryTab() {
  const [terms, setTerms] = useState<Term[]>([]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState<Term | null>(null);
  const [term, setTerm] = useState(''); const [definition, setDefinition] = useState('');
  const [sql, setSql] = useState(''); const [syn, setSyn] = useState('');
  const [busy, setBusy] = useState(false); const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const schema = useSchema();
  const [calcTable, setCalcTable] = useState(''); const [calcNote, setCalcNote] = useState('');
  const [calcBusy, setCalcBusy] = useState(false);

  const load = useCallback(async () => {
    try { setTerms(await api.get<Term[]>('/glossary')); } catch (e) { setError(errMsg(e)); } finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const reset = () => { setCalcTable(''); setCalcNote(''); setEditing(null); setTerm(''); setDefinition(''); setSql(''); setSyn(''); };
  const startEdit = (t: Term) => { setEditing(t); setTerm(t.term); setDefinition(t.definition); setSql(t.sql_expression || ''); setSyn(t.synonyms.join(', ')); };

  const save = async () => {
    setBusy(true); setError(null);
    const body = { term, definition, sql_expression: sql || null, synonyms: syn.split(',').map(s => s.trim()).filter(Boolean) };
    try {
      if (editing) await api.put(`/glossary/${editing.id}`, body); else await api.post('/glossary', body);
      reset(); await load(); setPreview(null);
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  const remove = async (id: number) => {
    if (!window.confirm('Delete this definition?')) return;
    try { await api.delete(`/glossary/${id}`); await load(); } catch (e) { setError(errMsg(e)); }
  };
  const showPreview = async () => {
    try { setPreview((await api.get<{ prompt_block: string }>('/glossary/preview')).prompt_block || 'Nothing defined yet.'); }
    catch (e) { setError(errMsg(e)); }
  };

  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <TabIntro id="glossary" />
      <Card className="lg:col-span-2 space-y-3 self-start">
        <h3 className="font-semibold text-gray-900">{editing ? 'Edit definition' : 'Define a business term'}</h3>
        <p className="text-sm text-gray-700">Vela uses these meanings every time someone asks a question, so everyone gets the same number.</p>
        <Field label="Term"><input className={inputCls} value={term} onChange={e => setTerm(e.target.value)} placeholder="Revenue" /></Field>
        <Field label="What it means"><textarea className={inputCls} rows={3} value={definition} onChange={e => setDefinition(e.target.value)} placeholder="Paid orders minus refunds, excluding tax" /></Field>
        <Field label="Other words people use" hint="Comma separated"><input className={inputCls} value={syn} onChange={e => setSyn(e.target.value)} placeholder="sales, turnover" /></Field>
        <div className="rounded-lg border border-gray-200 bg-gray-50 p-3 space-y-2">
          <p className="text-sm font-medium text-gray-800">Make the number exact (optional)</p>
          <p className="text-xs text-gray-600">Pick the table and Vela works out the calculation from your definition above, tests it, and uses it every time.</p>
          <TableSelect tables={schema.tables} value={calcTable} onChange={setCalcTable} loading={schema.loading} error={schema.error} optional />
          <Btn kind="ghost" busy={calcBusy} disabled={!calcTable || !definition.trim()} onClick={async () => {
            setCalcBusy(true); setError(null);
            try {
              const d = await api.post<Draft>('/ai/draft', { kind: 'term', description: `${term}: ${definition}`, table_name: calcTable });
              setSql(d.sql); setCalcNote(d.explanation);
            } catch (e) { setError(errMsg(e)); } finally { setCalcBusy(false); }
          }}>Work out the calculation</Btn>
          {sql && (
            <div className="text-sm text-gray-900">
              <p><b>Vela will calculate it as:</b> {calcNote || 'as defined above'}</p>
              <TechDetails sql={sql} />
              <button type="button" className="text-xs text-red-700 underline mt-1" onClick={() => { setSql(''); setCalcNote(''); }}>Remove exact calculation</button>
            </div>
          )}
        </div>
        <ErrorNote message={error} />
        <div className="flex gap-2">
          <Btn onClick={save} busy={busy} disabled={!term.trim() || !definition.trim()}>{editing ? 'Save changes' : 'Add term'}</Btn>
          {editing && <Btn kind="ghost" onClick={reset}>Cancel</Btn>}
        </div>
      </Card>
      <Card className="lg:col-span-3">
        <div className="flex items-center justify-between mb-3">
          <h3 className="font-semibold text-gray-900">Your definitions</h3>
          <Btn kind="ghost" onClick={showPreview}>What the AI sees</Btn>
        </div>
        {preview && <pre className="text-xs bg-gray-50 border border-gray-200 rounded-lg p-3 mb-4 whitespace-pre-wrap text-gray-800">{preview}</pre>}
        {loading ? <p className="text-sm text-gray-600">Loading…</p> : terms.length === 0 ? (
          <Empty title="No definitions yet" text="Start with the words your team argues about: revenue, active customer, churn." />
        ) : (
          <ul className="divide-y divide-gray-200">
            {terms.map(t => (
              <li key={t.id} className="py-3 flex gap-3">
                <div className="flex-1 min-w-0">
                  <p className="font-medium text-gray-900">{t.term}{t.synonyms.length > 0 && <span className="font-normal text-gray-600"> · also “{t.synonyms.join('”, “')}”</span>}</p>
                  <p className="text-sm text-gray-800 mt-0.5">{t.definition}</p>
                  {t.sql_expression && <TechDetails sql={t.sql_expression} />}
                </div>
                <button aria-label={`Edit ${t.term}`} onClick={() => startEdit(t)} className="p-1.5 text-gray-600 hover:text-blue-600"><Pencil className="size-4" /></button>
                <button aria-label={`Delete ${t.term}`} onClick={() => remove(t.id)} className="p-1.5 text-gray-600 hover:text-red-600"><Trash2 className="size-4" /></button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
