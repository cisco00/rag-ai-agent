import { ArrowRight, MessageSquare } from 'lucide-react';
import { Card } from './ui';
import { SECTIONS } from './copy';

export function StartHere({ onOpen, onAsk }: { onOpen: (id: string) => void; onAsk?: (q: string) => void }) {
  return (
    <div className="space-y-6">
      <Card>
        <h2 className="text-lg font-semibold text-gray-900">What is the Business Hub?</h2>
        <p className="text-gray-800 mt-2 max-w-3xl">
          It is where you teach Vela how <i>your</i> business works, in plain words. The more you add, the more Vela's
          answers sound like you: they use your words, your groups of customers and your targets.
        </p>
        <ul className="text-sm text-gray-800 mt-3 space-y-1 list-disc pl-5">
          <li>Nothing here is required. You can ask Vela questions without setting anything up.</li>
          <li>You never write SQL. Pick a table from the list and describe what you mean in a sentence.</li>
          <li>Start with step 1 and stop whenever you like. Each step takes a couple of minutes.</li>
        </ul>
        {onAsk && (
          <button type="button" onClick={() => onAsk('')}
            className="mt-4 inline-flex items-center gap-2 text-sm font-medium text-blue-700 hover:underline">
            <MessageSquare className="size-4" aria-hidden /> Just want an answer? Ask a question in AI Query
          </button>
        )}
      </Card>

      <div>
        <h2 className="text-sm font-semibold uppercase tracking-wide text-gray-700 mb-3">Suggested order</h2>
        <ol className="grid gap-3 md:grid-cols-2">
          {SECTIONS.map((s, i) => (
            <li key={s.id}>
              <Card className="h-full flex flex-col">
                <div className="flex items-start gap-3">
                  <span className="size-7 shrink-0 rounded-full bg-blue-600 text-white text-sm font-semibold flex items-center justify-center" aria-hidden>{i + 1}</span>
                  <div className="min-w-0">
                    <p className="font-semibold text-gray-900">{s.label}</p>
                    <p className="text-sm text-blue-800 font-medium">{s.question}</p>
                  </div>
                </div>
                <p className="text-sm text-gray-800 mt-3">{s.what}</p>
                <p className="text-sm text-gray-700 mt-2"><b>Example:</b> {s.example}</p>
                <div className="mt-auto pt-4 flex items-center justify-between">
                  <span className="text-xs text-gray-600">About {s.minutes} min</span>
                  <button type="button" onClick={() => onOpen(s.id)}
                    className="inline-flex items-center gap-1.5 text-sm font-medium text-blue-700 hover:underline">
                    Open <ArrowRight className="size-4" aria-hidden />
                  </button>
                </div>
              </Card>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}
