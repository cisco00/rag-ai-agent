/**
 * AnswerReport.tsx — turns the analyst's text answer into a readable report.
 *
 * The backend prompt (config.py) asks for: DATA QUALITY NOTES, 1. DIRECT ANSWER, 2. KEY FINDINGS,
 * 3. STRATEGIC INSIGHTS (+ Uncertainty & Scenarios), 4. RECOMMENDED NEXT STEPS and a final risk line.
 * We parse those sections and show: a headline card, a findings table/cards with confidence badges,
 * insight cards, scenarios, next steps, a risk strip and collapsed data notes.
 * Anything we do not recognise is shown as formatted text, so a normal short answer looks normal.
 */
import { useMemo, type ReactNode } from 'react';
import { AlertTriangle, Target, Lightbulb, ShieldAlert, ListChecks, TrendingUp, TrendingDown, ChevronDown } from 'lucide-react';

/* ───────────────────────── inline formatting ───────────────────────── */

function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;  // bold may contain `code`; its inner text is formatted again
  let last = 0, m: RegExpExecArray | null, i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const tok = m[0];
    out.push(tok.startsWith('**')
      ? <strong key={i++} className="font-semibold">{inline(tok.slice(2, -2))}</strong>
      : <code key={i++} className="px-1 py-0.5 rounded bg-gray-100 text-[0.9em] font-mono">{tok.slice(1, -1)}</code>);
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const CONF = /\*{0,2}\[\s*Confidence:\s*([A-Za-z]+)[^\]]*\]\*{0,2}/i;
function ConfidenceBadge({ level }: { level: string }) {
  const l = level.toLowerCase();
  const cls = l.startsWith('high') ? 'bg-emerald-100 text-emerald-800' : l.startsWith('med') ? 'bg-amber-100 text-amber-800' : 'bg-red-100 text-red-800';
  return <span className={`inline-block text-[11px] font-bold uppercase tracking-wide px-2 py-0.5 rounded-full ${cls}`}>{level} confidence</span>;
}

/* ───────────────────────── markdown-lite (paragraphs, bullets, tables) ───────────────────────── */

const isTableRow = (l: string) => /^\s*\|.*\|\s*$/.test(l);
const isDivider = (l: string) => /^\s*\|?[\s:|-]+\|?\s*$/.test(l) && l.includes('-');
const cells = (l: string) => l.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());

function Blocks({ text, className = '' }: { text: string; className?: string }) {
  const lines = text.split('\n');
  const nodes: ReactNode[] = [];
  let i = 0, k = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (isTableRow(line)) {
      const rows: string[][] = [];
      while (i < lines.length && isTableRow(lines[i])) { if (!isDivider(lines[i])) rows.push(cells(lines[i])); i++; }
      const [head, ...body] = rows;
      nodes.push(
        <div key={k++} className="overflow-x-auto my-3 rounded-xl border border-gray-200">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50"><tr>{head.map((h, j) => <th key={j} className="text-left font-semibold text-gray-700 px-3 py-2 whitespace-nowrap">{inline(h)}</th>)}</tr></thead>
            <tbody>{body.map((r, ri) => <tr key={ri} className="border-t border-gray-100">{r.map((c, j) => <td key={j} className="px-3 py-2 text-gray-900 align-top">{inline(c)}</td>)}</tr>)}</tbody>
          </table>
        </div>);
      continue;
    }
    if (/^\s*([-*•])\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*([-*•])\s+/.test(lines[i])) { items.push(lines[i].replace(/^\s*([-*•])\s+/, '')); i++; }
      nodes.push(<ul key={k++} className="list-disc pl-5 my-2 space-y-1 text-gray-900">{items.map((t, j) => <li key={j}>{inline(t)}</li>)}</ul>);
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !isTableRow(lines[i]) && !/^\s*([-*•])\s+/.test(lines[i])) { para.push(lines[i]); i++; }
    nodes.push(<p key={k++} className="my-2 leading-relaxed text-gray-900">{inline(para.join(' '))}</p>);
  }
  return <div className={className}>{nodes}</div>;
}

/* ───────────────────────── parsing ───────────────────────── */

type SectionId = 'notes' | 'answer' | 'findings' | 'insights' | 'steps';
const HEAD = /^\s*(?:#{1,4}\s*)?\**\s*(?:\d\.\s*)?(DATA QUALITY NOTES|DIRECT ANSWER|KEY FINDINGS|STRATEGIC INSIGHTS|RECOMMENDED NEXT STEPS)\s*\**\s*:?\s*\**\s*$/i;
const ID: Record<string, SectionId> = { 'DATA QUALITY NOTES': 'notes', 'DIRECT ANSWER': 'answer', 'KEY FINDINGS': 'findings', 'STRATEGIC INSIGHTS': 'insights', 'RECOMMENDED NEXT STEPS': 'steps' };
const RISK = /Overall recommendation risk:\s*\**\s*([A-Za-z]+)\s*\**\s*\|\s*Confidence in action:\s*\**\s*(\d+)\s*%\s*\|\s*Primary assumption:\s*(.+)/i;

interface Insight { tag: string; title: string; observation: string; impact: string; action: string; rest: string[] }
interface Parsed {
  preface: string; sections: Partial<Record<SectionId, string>>; risk?: { level: string; conf: string; assumption: string };
}

export function parseReport(text: string): Parsed | null {
  const lines = text.replace(/\r/g, '').split('\n');
  const sections: Partial<Record<SectionId, string[]>> = {};
  const preface: string[] = [];
  let cur: SectionId | null = null, risk: Parsed['risk'];
  for (const l of lines) {
    const r = l.match(RISK);
    if (r) { risk = { level: r[1], conf: r[2], assumption: r[3].replace(/\*+$/, '').trim() }; continue; }
    const h = l.match(HEAD);
    if (h) { cur = ID[h[1].toUpperCase()]; sections[cur] = []; continue; }
    (cur ? sections[cur]! : preface).push(l);
  }
  if (!sections.answer && !sections.findings && !sections.insights) return null;
  const joined: Partial<Record<SectionId, string>> = {};
  (Object.keys(sections) as SectionId[]).forEach(k => { joined[k] = sections[k]!.join('\n').trim(); });
  return { preface: preface.join('\n').trim(), sections: joined, risk };
}

const TAGLINE = /^\s*(?:[-*•]\s*)?\**\s*\[([^\]]+)\]\s*\**\s*(.*)$/;
const LABEL = /^\s*(?:[-*•→>]+\s*)*\**\s*(Observation|Business Impact|Specific Action)\s*\**\s*[:\-–]?\s*\**\s*(.*)$/i;

export function parseInsights(text: string): { insights: Insight[]; scenarios: string } {
  const [body, scen = ''] = text.split(/\n\s*\**\s*Uncertainty\s*(?:&|and)\s*Scenarios\s*\**\s*:?\s*\**\s*/i);
  const insights: Insight[] = [];
  let cur: Insight | null = null, field: 'observation' | 'impact' | 'action' | null = null;
  for (const raw of body.split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    const t = line.match(TAGLINE);
    if (t && !LABEL.test(line)) { cur = { tag: t[1], title: t[2].replace(/\*+/g, '').trim(), observation: '', impact: '', action: '', rest: [] }; insights.push(cur); field = null; continue; }
    if (!cur) continue;
    const l = line.match(LABEL);
    if (l) {
      const key = l[1].toLowerCase();
      field = key.startsWith('obs') ? 'observation' : key.includes('impact') ? 'impact' : 'action';
      cur[field] = l[2].trim();
    } else if (field) { cur[field] += ' ' + line.replace(/^[-*•→]\s*/, ''); }
    else cur.rest.push(line);
  }
  return { insights, scenarios: scen.trim() };
}

/* ───────────────────────── pieces ───────────────────────── */

const TAG_STYLE = (tag: string) => {
  const t = tag.toLowerCase();
  if (t.includes('risk') || t.includes('anomal')) return { ring: 'border-red-200', chip: 'bg-red-100 text-red-800', Icon: ShieldAlert };
  if (t.includes('quick')) return { ring: 'border-emerald-200', chip: 'bg-emerald-100 text-emerald-800', Icon: Lightbulb };
  if (t.includes('complex')) return { ring: 'border-violet-200', chip: 'bg-violet-100 text-violet-800', Icon: Target };
  return { ring: 'border-blue-200', chip: 'bg-blue-100 text-blue-800', Icon: Lightbulb };
};

function Row({ label, text }: { label: string; text: string }) {
  if (!text.trim()) return null;
  return (
    <div className="grid sm:grid-cols-[110px_1fr] gap-x-3 gap-y-0.5 text-sm">
      <dt className="text-xs font-bold uppercase tracking-wide text-gray-500 pt-0.5">{label}</dt>
      <dd className="text-gray-900 leading-relaxed">{inline(text.trim())}</dd>
    </div>
  );
}

function Findings({ text }: { text: string }) {
  // split into table/other blocks and paragraphs; paragraphs carrying a confidence tag become cards
  const parts = text.split(/\n{2,}/).map(p => p.trim()).filter(Boolean);
  return (
    <div className="space-y-3">
      {parts.map((p, i) => {
        if (isTableRow(p.split('\n')[0])) return <Blocks key={i} text={p} />;
        const m = p.match(CONF);
        const body = p.replace(CONF, '').trim();
        return (
          <div key={i} className="rounded-xl border border-gray-200 bg-white p-4">
            {m && <div className="mb-2"><ConfidenceBadge level={m[1]} /></div>}
            <Blocks text={body} />
          </div>);
      })}
    </div>
  );
}

function SectionTitle({ icon: Icon, children }: { icon: typeof Target; children: ReactNode }) {
  return <h3 className="flex items-center gap-2 text-sm font-bold uppercase tracking-wide text-gray-700 mt-6 mb-3"><Icon className="size-4 text-blue-600" aria-hidden />{children}</h3>;
}

/* ───────────────────────── main component ───────────────────────── */

export function AnswerReport({ text }: { text: string }) {
  const parsed = useMemo(() => parseReport(text || ''), [text]);
  if (!parsed) return <Blocks text={text || ''} className="text-sm md:text-base" />;
  const { sections: s, risk, preface } = parsed;
  const ins = s.insights ? parseInsights(s.insights) : null;
  const riskTone = !risk ? '' : /low/i.test(risk.level) ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
    : /high/i.test(risk.level) ? 'bg-red-50 border-red-200 text-red-900' : 'bg-amber-50 border-amber-200 text-amber-900';
  const scen = ins?.scenarios ?? '';
  const best = scen.match(/best case[^:]*:\s*([\s\S]*?)(?=\n?\s*[-*•]?\s*\**worst case|$)/i)?.[1]?.trim();
  const worst = scen.match(/worst case[^:]*:\s*([\s\S]*)$/i)?.[1]?.trim();

  return (
    <div className="text-sm md:text-base">
      {preface && <Blocks text={preface} />}

      {s.answer && (
        <div className="rounded-2xl border border-blue-200 bg-blue-50 p-4 md:p-5">
          <p className="text-xs font-bold uppercase tracking-wide text-blue-800 mb-1">The answer</p>
          <div className="text-base md:text-lg font-medium text-gray-900 leading-snug"><Blocks text={s.answer} /></div>
        </div>)}

      {s.findings && (<><SectionTitle icon={TrendingUp}>What the data shows</SectionTitle><Findings text={s.findings} /></>)}

      {ins && ins.insights.length > 0 && (
        <>
          <SectionTitle icon={Lightbulb}>What to do about it</SectionTitle>
          <div className="grid gap-3 md:grid-cols-2">
            {ins.insights.map((x, i) => {
              const st = TAG_STYLE(x.tag);
              return (
                <div key={i} className={`rounded-xl border ${st.ring} bg-white p-4 space-y-2`}>
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className={`inline-flex items-center gap-1 text-[11px] font-bold px-2 py-0.5 rounded-full ${st.chip}`}><st.Icon className="size-3" aria-hidden />{x.tag}</span>
                    {x.title && <span className="font-semibold text-gray-900">{x.title}</span>}
                  </div>
                  <dl className="space-y-1.5">
                    <Row label="Seen in data" text={x.observation} />
                    <Row label="Impact" text={x.impact} />
                    <Row label="Action" text={x.action} />
                  </dl>
                  {x.rest.length > 0 && <Blocks text={x.rest.join('\n')} />}
                </div>);
            })}
          </div>
          {(best || worst) && (
            <div className="grid sm:grid-cols-2 gap-3 mt-3">
              {best && <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm"><p className="flex items-center gap-1.5 font-bold text-emerald-800 mb-1"><TrendingUp className="size-4" aria-hidden />If things go well</p><span className="text-gray-900">{inline(best)}</span></div>}
              {worst && <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm"><p className="flex items-center gap-1.5 font-bold text-red-800 mb-1"><TrendingDown className="size-4" aria-hidden />If they don't</p><span className="text-gray-900">{inline(worst)}</span></div>}
              <p className="sm:col-span-2 text-xs text-gray-600">Scenarios are assumptions (±20%), not measurements.</p>
            </div>)}
          {!best && !worst && scen && <Blocks text={scen} className="mt-3 text-sm" />}
        </>)}
      {s.insights && ins && ins.insights.length === 0 && <><SectionTitle icon={Lightbulb}>What to do about it</SectionTitle><Blocks text={s.insights} /></>}

      {s.steps && (<><SectionTitle icon={ListChecks}>Next steps</SectionTitle><Blocks text={s.steps} /></>)}

      {risk && (
        <div className={`mt-6 rounded-xl border p-3 text-sm ${riskTone}`}>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-semibold">
            <span>Risk: {risk.level}</span><span>Confidence in action: {risk.conf}%</span>
          </div>
          <p className="mt-1 text-[13px]"><span className="font-semibold">Rests on:</span> {risk.assumption}</p>
        </div>)}

      {s.notes && (
        <details className="group mt-4 rounded-xl border border-amber-200 bg-amber-50">
          <summary className="flex items-center gap-2 px-3 py-2 cursor-pointer select-none text-sm font-semibold text-amber-900 list-none">
            <AlertTriangle className="size-4" aria-hidden /> Data notes <span className="font-normal text-amber-800">(sample size, missing values, dates)</span>
            <ChevronDown className="size-4 ml-auto transition-transform group-open:rotate-180" aria-hidden />
          </summary>
          <div className="px-3 pb-3 text-sm text-amber-950"><Blocks text={s.notes} /></div>
        </details>)}
    </div>
  );
}
