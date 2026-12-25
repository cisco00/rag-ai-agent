// Turns technical error text (driver messages, JavaScript internals, HTTP codes) into plain language.
// The backend already does this for most errors; this is the safety net for anything that slips through
// (older servers, gateway pages, browser/JS errors) and the place HTTP status codes become sentences.

export const TECH_MARK = '[[technical]]';

const BY_STATUS: Record<number, string> = {
  400: "We couldn't complete that request. Please check what you entered and try again.",
  401: 'Your session has expired or you are not signed in. Please sign in again.',
  403: "You don't have permission to do that. Ask your organization admin for access.",
  404: "We couldn't find what you asked for. It may have been moved or deleted.",
  408: 'That took too long. Please try again.',
  409: 'That conflicts with something that already exists. Refresh the page and try again.',
  413: 'That file or request is too large. Try a smaller one.',
  422: 'Some details are missing or not in the right format. Please check and try again.',
  429: "You're doing that too quickly. Please wait a moment and try again.",
  500: 'Something went wrong on our side. Please try again in a moment.',
  501: "That feature isn't available in this setup.",
  502: 'The service is temporarily unavailable. Please try again in a minute.',
  503: 'The service is temporarily unavailable. Please try again in a minute.',
  504: 'The service took too long to respond. Please try again.',
};

export function messageForStatus(status?: number): string {
  if (!status) return BY_STATUS[500];
  return BY_STATUS[status] || (status >= 500 ? BY_STATUS[500] : BY_STATUS[400]);
}

const RAW =
  /psycopg|sqlalchemy|\[SQL:|Traceback|\bErrno\b|<class '|NoneType|has no attribute|\bKeyError\b|\bTypeError\b|\bValueError\b|\bIndexError\b|JSONDecodeError|OperationalError|IntegrityError|ProgrammingError|UndefinedTable|UndefinedColumn|File "|\/app\/|Max retries exceeded|Unexpected token|is not valid JSON|JSON\.parse|Cannot read propert(y|ies)|is not a function|is not iterable|undefined is not|of undefined|of null|is not defined|Maximum call stack|NetworkError when attempting|Load failed|\bECONN|ERR_[A-Z_]{4,}|<!DOCTYPE|<html|Failed to fetch/i;

const RULES: [RegExp, string][] = [
  [/unexpected token '?<|<!doctype|<html|application failed to respond|bad gateway/i,
    'The service is starting up or temporarily unavailable. Please try again in a minute.'],
  [/unexpected token|is not valid json|json\.parse|jsondecode|expecting value/i,
    'We received a response we could not read. Please try again; if it keeps happening, contact support.'],
  [/failed to fetch|networkerror|load failed|err_internet_disconnected|err_network|econn/i,
    "Can't reach the server right now. Check your connection and try again."],
  [/psycopg|sqlalchemy|\[sql:|operationalerror|integrityerror|programmingerror|undefinedtable|undefinedcolumn/i,
    'The database could not complete that request. Please check your data and try again.'],
  [/cannot read propert|is not a function|is not iterable|undefined is not|of undefined|of null|is not defined|maximum call stack|nonetype|has no attribute|keyerror|typeerror|valueerror|indexerror/i,
    'Something unexpected happened on this screen. Please try again; if it keeps happening, refresh the page or contact support.'],
];

/** Plain-language version of any error text. Messages already written for people are returned unchanged. */
export function friendlyMessage(raw: unknown, status?: number): string {
  let text = typeof raw === 'string' ? raw : raw instanceof Error ? raw.message : raw == null ? '' : String(raw);
  if (text.includes(TECH_MARK)) text = text.split(TECH_MARK)[0];
  text = text.split(/\n\s*\nWhat to try:/)[0].trim();   // banners and toasts get the lead sentence; the full text is on error.fullDetail
  text = text.replace(/^[1-5]\d\d:\s+/, '');   // "400: message" -> "message"
  if (!text) return messageForStatus(status);
  if (/^request failed \(\d{3}\)$/i.test(text)) return messageForStatus(status ?? Number(text.match(/\d{3}/)![0]));
  if (!RAW.test(text)) return text;
  for (const [rx, msg] of RULES) if (rx.test(text)) return msg;
  return messageForStatus(status);
}

/** FastAPI validation arrays (older servers) -> "Email must be a valid email address; ..." */
export function validationText(items: any[]): string {
  const parts = items.slice(0, 5).map((e) => {
    const loc = (Array.isArray(e?.loc) ? e.loc : []).filter((p: any) => !['body', 'query', 'path', 'header'].includes(String(p)));
    const field = String(loc[loc.length - 1] ?? 'A field').replace(/_/g, ' ');
    const label = field.charAt(0).toUpperCase() + field.slice(1);
    const msg = String(e?.msg ?? '').toLowerCase();
    const what = e?.type === 'missing' || msg.includes('field required') ? 'is required'
      : msg.includes('valid email') ? 'must be a valid email address'
      : msg.includes('at least') ? 'is too short'
      : msg.includes('at most') ? 'is too long'
      : msg.includes('valid integer') || msg.includes('valid number') ? 'must be a number'
      : "isn't valid";
    return `${label} ${what}`;
  });
  return `Please check these details: ${parts.join('; ')}.`;
}
