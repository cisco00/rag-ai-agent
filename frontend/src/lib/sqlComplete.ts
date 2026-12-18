/**
 * sqlComplete.ts — context-aware SQL suggestions (pure functions, no editor dependency).
 *
 * Given the text and the cursor position it works out what the user is about to type:
 *   after FROM / JOIN / INTO / UPDATE   → table names
 *   after SELECT / WHERE / ON / BY …    → columns of the tables used in the query (+ functions)
 *   after  table.  or  alias.           → columns of that table
 *   after a table name                  → the keywords that normally come next (WHERE, JOIN, GROUP BY …)
 */

export interface SqlSchema {
  tables: string[];
  columns: Record<string, string[]>;                       // table → column names
  columnTypes?: Record<string, Record<string, string>>;    // table → column → type
}

export interface Suggestion {
  label: string;
  type: 'keyword' | 'type' | 'property' | 'function';
  detail?: string;
  apply?: string;            // text to insert when different from label
  snippet?: string;          // CodeMirror snippet template, e.g. "COUNT(${})"
  boost?: number;
}

export interface SuggestResult { from: number; options: Suggestion[] }

const FUNCTIONS = [
  'COUNT', 'SUM', 'AVG', 'MIN', 'MAX', 'ROUND', 'COALESCE', 'NULLIF', 'CAST', 'LOWER', 'UPPER',
  'LENGTH', 'TRIM', 'SUBSTR', 'REPLACE', 'CONCAT', 'ABS', 'DATE', 'STRFTIME', 'DATE_TRUNC', 'EXTRACT',
];

const NEXT_AFTER_TABLE = ['WHERE', 'JOIN', 'LEFT JOIN', 'INNER JOIN', 'RIGHT JOIN', 'GROUP BY', 'ORDER BY', 'LIMIT', 'UNION'];
const ALL_KEYWORDS = [
  'SELECT', 'DISTINCT', 'FROM', 'WHERE', 'JOIN', 'LEFT JOIN', 'INNER JOIN', 'RIGHT JOIN', 'FULL JOIN', 'CROSS JOIN',
  'ON', 'USING', 'GROUP BY', 'ORDER BY', 'HAVING', 'LIMIT', 'OFFSET', 'AS', 'AND', 'OR', 'NOT', 'IN', 'LIKE',
  'ILIKE', 'BETWEEN', 'IS NULL', 'IS NOT NULL', 'EXISTS', 'UNION', 'UNION ALL', 'WITH', 'CASE', 'WHEN', 'THEN',
  'ELSE', 'END', 'ASC', 'DESC',
];

const CLAUSE_KEYWORDS = new Set([
  'SELECT', 'FROM', 'JOIN', 'INTO', 'UPDATE', 'TABLE', 'WHERE', 'ON', 'BY', 'HAVING', 'SET', 'AND', 'OR',
  'LIMIT', 'OFFSET', 'WITH', 'UNION', 'DISTINCT', 'USING',
]);
const TABLE_KEYWORDS = new Set(['FROM', 'JOIN', 'INTO', 'UPDATE', 'TABLE']);
const NOT_ALIAS = new Set([
  'WHERE', 'JOIN', 'LEFT', 'RIGHT', 'INNER', 'OUTER', 'FULL', 'CROSS', 'ON', 'GROUP', 'ORDER', 'LIMIT',
  'HAVING', 'UNION', 'USING', 'SET', 'WINDOW', 'OFFSET', 'NATURAL',
]);

const needsQuotes = (name: string) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name);
export const quoteIdent = (name: string) => (needsQuotes(name) ? `"${name.replace(/"/g, '""')}"` : name);
const unquote = (s: string) => (s.startsWith('"') && s.endsWith('"') ? s.slice(1, -1).replace(/""/g, '"') : s);

/** Remove comments and string contents so keywords inside them are ignored (keeps positions). */
function blank(text: string): string {
  return text
    .replace(/--[^\n]*/g, m => ' '.repeat(m.length))
    .replace(/\/\*[\s\S]*?\*\//g, m => m.replace(/[^\n]/g, ' '))
    .replace(/'(?:[^']|'')*'/g, m => "'" + ' '.repeat(Math.max(0, m.length - 2)) + "'");
}

/** The statement the cursor is in (statements are separated by ';'). */
function currentStatement(doc: string, pos: number): { text: string; offset: number } {
  const start = doc.lastIndexOf(';', pos - 1) + 1;
  let end = doc.indexOf(';', pos);
  if (end === -1) end = doc.length;
  return { text: doc.slice(start, end), offset: start };
}

interface Ref { table: string; alias?: string }

function findTable(schema: SqlSchema, name: string): string | undefined {
  const n = unquote(name).toLowerCase();
  return schema.tables.find(t => t.toLowerCase() === n);
}

/** Tables used in FROM / JOIN, with their aliases. */
function tableRefs(schema: SqlSchema, stmtBlank: string): Ref[] {
  const refs: Ref[] = [];
  const re = /\b(?:FROM|JOIN)\s+("(?:[^"]|"")+"|[\w.]+)(?:\s+(?:AS\s+)?([A-Za-z_]\w*))?/gi;
  let m: RegExpExecArray | null;
  while ((m = re.exec(stmtBlank))) {
    const table = findTable(schema, m[1].split('.').pop() ?? m[1]);
    if (!table) continue;
    const alias = m[2] && !NOT_ALIAS.has(m[2].toUpperCase()) ? m[2] : undefined;
    refs.push({ table, alias });
  }
  return refs;
}

function columnOptions(schema: SqlSchema, table: string, label?: string): Suggestion[] {
  const types = schema.columnTypes?.[table] ?? {};
  return (schema.columns[table] ?? []).map(c => ({
    label: quoteIdent(c),
    type: 'property' as const,
    detail: `${label ?? table}${types[c] ? ' · ' + types[c] : ''}`,
    boost: 5,
  }));
}

const kw = (labels: string[], boost = 0): Suggestion[] => labels.map(l => ({ label: l, type: 'keyword' as const, boost }));
const fn = (): Suggestion[] => FUNCTIONS.map(f => ({ label: f, type: 'function' as const, snippet: `${f}(\${})`, boost: -1 }));

/** Main entry: what should the autocomplete offer at `pos`? Returns null when nothing sensible. */
export function suggest(schema: SqlSchema | undefined, doc: string, pos: number, explicit = false): SuggestResult | null {
  const schemaSafe: SqlSchema = schema ?? { tables: [], columns: {} };
  const before = doc.slice(0, pos);

  // 1. table.  /  alias.  → columns of that table
  const dot = /("(?:[^"]|"")+"|[A-Za-z_]\w*)\.(\w*)$/.exec(before);
  if (dot) {
    const { text } = currentStatement(doc, pos);
    const refs = tableRefs(schemaSafe, blank(text));
    const qual = unquote(dot[1]).toLowerCase();
    const byAlias = refs.find(r => r.alias?.toLowerCase() === qual);
    const table = byAlias?.table ?? findTable(schemaSafe, dot[1]);
    if (!table) return null;
    return { from: pos - dot[2].length, options: columnOptions(schemaSafe, table) };
  }

  // 2. the word being typed
  const partialMatch = /"?[\w]*$/.exec(before);
  const partial = partialMatch ? partialMatch[0] : '';
  const from = pos - partial.length;
  const head = blank(before.slice(0, from));                     // everything before the word, noise removed
  const { text: stmtRaw, offset } = currentStatement(doc, pos);
  const stmt = blank(stmtRaw);
  const headInStmt = head.slice(offset);

  // 3. last significant token before the word
  const tokens = headInStmt.match(/"(?:[^"]|"")+"|[A-Za-z_]\w*|[(),*=<>!+\-/]+|\d+(?:\.\d+)?|'\s*'/g) ?? [];
  const last = tokens[tokens.length - 1];
  const lastUp = last ? last.toUpperCase() : '';
  const prev = tokens[tokens.length - 2]?.toUpperCase();

  // find the clause we are in
  let clause = '';
  for (let i = tokens.length - 1; i >= 0; i--) {
    const t = tokens[i].toUpperCase();
    if (CLAUSE_KEYWORDS.has(t)) { clause = t === 'BY' ? `${tokens[i - 1]?.toUpperCase() ?? ''} BY` : t; break; }
  }

  const refs = tableRefs(schemaSafe, stmt);
  const hasWord = partial.length > 0;
  const startOfStatement = tokens.length === 0;

  // 4. nothing typed and nothing implied → stay quiet unless the user pressed Ctrl+Space
  const expectsSomething = last === undefined || last === ',' || last === '(' || CLAUSE_KEYWORDS.has(lastUp) ||
    ['=', '<', '>', '!=', '<>', '+', '-', '*', '/'].includes(last);
  const afterTableName = clause && TABLE_KEYWORDS.has(clause) && !expectsSomething &&
    (prev === undefined || CLAUSE_KEYWORDS.has(prev) || prev === ',' || tokens.length >= 2);

  if (!hasWord && !expectsSomething && !afterTableName && !explicit) return null;

  const tableOpts = (): Suggestion[] => schemaSafe.tables.map(t => ({
    label: quoteIdent(t), type: 'type' as const,
    detail: `${(schemaSafe.columns[t] ?? []).length} column${(schemaSafe.columns[t] ?? []).length === 1 ? "" : "s"}`, boost: 8,
  }));

  const scopeColumns = (): Suggestion[] => {
    if (refs.length === 0) {
      // no FROM yet: offer columns from every table, tagged with their table
      return schemaSafe.tables.flatMap(t => columnOptions(schemaSafe, t)).slice(0, 400);
    }
    const multi = refs.length > 1;
    return refs.flatMap(r => columnOptions(schemaSafe, r.table, r.alias ?? r.table)).map(o =>
      multi ? { ...o } : o);
  };

  let options: Suggestion[] = [];

  if (startOfStatement) {
    options = kw(['SELECT', 'WITH'], 10);
  } else if (expectsSomething && TABLE_KEYWORDS.has(lastUp) ||
             (clause === 'FROM' && last === ',')) {
    options = tableOpts();                                     // FROM | JOIN | INTO | UPDATE | FROM a,
  } else if (hasWord && clause && TABLE_KEYWORDS.has(clause) && (CLAUSE_KEYWORDS.has(lastUp) || last === ',')) {
    options = tableOpts();                                     // typing the table name
  } else if (clause && TABLE_KEYWORDS.has(clause)) {
    // a table has been named: suggest what normally comes next
    options = [...kw(NEXT_AFTER_TABLE, 6), ...(clause === 'JOIN' ? kw(['ON'], 9) : [])];
    if (clause === 'FROM' && !hasWord && !explicit) options = kw(NEXT_AFTER_TABLE, 6);
  } else if (clause === 'SELECT' || clause === 'DISTINCT') {
    const afterExpr = !expectsSomething;
    options = afterExpr
      ? kw(['FROM', 'AS', 'DISTINCT'], 9)
      : [{ label: '*', type: 'keyword', boost: 9 }, ...scopeColumns(), ...fn(), ...kw(['DISTINCT', 'CASE'])];
    if (afterExpr) options = [...options, ...scopeColumns().slice(0, 0)];
  } else if (['WHERE', 'ON', 'AND', 'OR', 'HAVING', 'SET', 'USING'].includes(clause)) {
    const afterExpr = !expectsSomething;
    options = afterExpr
      ? [...kw(['AND', 'OR', 'IN', 'LIKE', 'BETWEEN', 'IS NULL', 'IS NOT NULL'], 7),
         ...kw(['GROUP BY', 'ORDER BY', 'LIMIT', 'JOIN', 'LEFT JOIN'], 3)]
      : [...scopeColumns(), ...fn(), ...kw(['NOT', 'EXISTS', 'CASE'])];
  } else if (clause === 'GROUP BY') {
    options = !expectsSomething ? kw(['HAVING', 'ORDER BY', 'LIMIT'], 8) : scopeColumns();
  } else if (clause === 'ORDER BY') {
    options = !expectsSomething ? kw(['ASC', 'DESC', 'LIMIT', 'OFFSET'], 8) : [...scopeColumns(), ...fn()];
  } else if (clause === 'LIMIT' || clause === 'OFFSET') {
    options = [];
  } else {
    options = [...kw(ALL_KEYWORDS), ...tableOpts(), ...scopeColumns(), ...fn()];
  }

  if (options.length === 0) return null;
  // keep an explicit Ctrl+Space useful anywhere
  if (explicit && !hasWord && options.length < 5) options = [...options, ...kw(ALL_KEYWORDS), ...tableOpts()];
  return { from, options };
}
