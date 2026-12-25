/** Shows an API error that follows the backend's friendly format:
 *    "<Title>. <Explanation>\n\nWhat to try:\n- step\n- step\n\n[[technical]]\n<details>"
 *  Plain messages (no format) are shown as-is. */
import { useState } from 'react';
import { AlertCircle, ChevronDown } from 'lucide-react';

const MARK = '[[technical]]';

function inlineCode(text: string) {
  return text.split(/(`[^`]+`)/g).map((part, i) =>
    part.startsWith('`') && part.endsWith('`')
      ? <code key={i} className="px-1 py-0.5 rounded bg-red-100 text-red-900 text-[0.85em]">{part.slice(1, -1)}</code>
      : <span key={i}>{part}</span>);
}

export function parseFriendly(raw: string) {
  const [head, technical = ''] = raw.split(MARK);
  const [lead, ...rest] = head.trim().split(/\n\s*\nWhat to try:\s*\n/);
  const steps = rest.join('\n').split('\n').map(l => l.replace(/^\s*-\s*/, '').trim()).filter(Boolean);
  const m = lead.match(/^(.+?\.)\s+([\s\S]*)$/);
  return { title: m ? m[1].replace(/\.$/, '') : '', message: m ? m[2] : lead.trim(), steps, technical: technical.trim() };
}

export function FriendlyError({ message, heading = 'Connection failed' }: { message: string; heading?: string }) {
  const [open, setOpen] = useState(false);
  const e = parseFriendly(message || '');
  return (
    <div role="alert" className="flex items-start gap-3 p-4 bg-red-50 border border-red-200 rounded-lg text-red-800">
      <AlertCircle className="size-5 shrink-0 mt-0.5" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{e.title || heading}</p>
        <p className="text-sm mt-1">{inlineCode(e.message)}</p>
        {e.steps.length > 0 && (
          <div className="mt-3">
            <p className="text-sm font-medium">What to try</p>
            <ul className="mt-1 list-disc pl-5 space-y-1 text-sm">
              {e.steps.map((s, i) => <li key={i}>{inlineCode(s)}</li>)}
            </ul>
          </div>
        )}
        {e.technical && (
          <div className="mt-3">
            <button type="button" onClick={() => setOpen(o => !o)} aria-expanded={open}
              className="flex items-center gap-1 text-xs font-medium text-red-700 hover:underline">
              <ChevronDown className={`size-3.5 transition-transform ${open ? 'rotate-180' : ''}`} />
              {open ? 'Hide technical details' : 'Show technical details'}
            </button>
            {open && <pre className="mt-2 p-2 rounded bg-white/70 border border-red-200 text-xs whitespace-pre-wrap break-words text-red-900">{e.technical}</pre>}
          </div>
        )}
      </div>
    </div>
  );
}
