import { useEffect, useState } from 'react';
import { api } from './api';
import type { SqlSchema } from './sqlComplete';

interface TableInfo { name: string; columns: { name: string; type: string }[] }

// One fetch per page load, shared by every editor on the page.
let cache: Promise<SqlSchema> | null = null;

function load(): Promise<SqlSchema> {
  if (!cache) {
    cache = api.get<TableInfo[]>('/schema').then(tables => {
      const schema: SqlSchema = { tables: [], columns: {}, columnTypes: {} };
      for (const t of tables) {
        schema.tables.push(t.name);
        schema.columns[t.name] = t.columns.map(c => c.name);
        schema.columnTypes![t.name] = Object.fromEntries(t.columns.map(c => [c.name, c.type]));
      }
      return schema;
    }).catch(() => { cache = null; return { tables: [], columns: {} } as SqlSchema; });
  }
  return cache;
}

/** Tables and columns of the connected data, for SQL autocomplete. Empty until loaded. */
export function useSqlSchema(): SqlSchema | undefined {
  const [schema, setSchema] = useState<SqlSchema | undefined>();
  useEffect(() => {
    let live = true;
    load().then(s => { if (live) setSchema(s); });
    return () => { live = false; };
  }, []);
  return schema;
}

/** Call after importing or changing tables so the next editor sees them. */
export function resetSqlSchemaCache() { cache = null; }
