/**
 * SqlEditor.tsx — CodeMirror 6 SQL editor with schema-aware autocomplete
 *
 * Props:
 *   value        — controlled SQL string
 *   onChange     — called on every edit
 *   onRun        — called when Cmd/Ctrl+Enter is pressed
 *   schema       — { tables: string[], columns: Record<tableName, string[]> }
 *                  used to power autocomplete suggestions
 *   readOnly     — disables editing (for displaying generated SQL)
 *   height       — CSS height string, default '160px'
 *   placeholder  — placeholder text
 */

import { useEffect, useRef, useCallback } from 'react';
import { EditorState, Compartment } from '@codemirror/state';
import { EditorView, keymap, placeholder as cmPlaceholder, lineNumbers, highlightActiveLine } from '@codemirror/view';
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { sql, SQLDialect, schemaCompletionSource } from '@codemirror/lang-sql';
import { autocompletion, completionKeymap, CompletionContext, CompletionResult } from '@codemirror/autocomplete';
import { oneDark } from '@codemirror/theme-one-dark';
import { syntaxHighlighting, defaultHighlightStyle } from '@codemirror/language';

export interface SqlSchema {
  tables: string[];
  columns: Record<string, string[]>;   // table → column names
}

interface SqlEditorProps {
  value: string;
  onChange?: (value: string) => void;
  onRun?: () => void;
  schema?: SqlSchema;
  readOnly?: boolean;
  height?: string;
  placeholder?: string;
  darkMode?: boolean;
}

function buildCompletionSource(schema?: SqlSchema) {
  if (!schema) return undefined;

  const tableNames = schema.tables;
  const columnMap  = schema.columns;

  return (ctx: CompletionContext): CompletionResult | null => {
    // Match word at cursor (letters, digits, underscore, dot)
    const word = ctx.matchBefore(/[\w.]+/);
    if (!word) return null;
    if (word.from === word.to && !ctx.explicit) return null;

    const text  = word.text;
    const dotIdx = text.lastIndexOf('.');

    // After a dot: suggest columns for the named table
    if (dotIdx > 0) {
      const tablePart = text.slice(0, dotIdx).toLowerCase();
      const colPart   = text.slice(dotIdx + 1);
      const match = tableNames.find(t => t.toLowerCase() === tablePart);
      if (match) {
        const cols = columnMap[match] ?? [];
        return {
          from: word.from + dotIdx + 1,
          options: cols.map(c => ({ label: c, type: 'property' })),
          filter: true,
        };
      }
      return null;
    }

    // No dot: suggest SQL keywords + table names
    const keywords = [
      'SELECT', 'FROM', 'WHERE', 'JOIN', 'LEFT JOIN', 'INNER JOIN', 'GROUP BY',
      'ORDER BY', 'HAVING', 'LIMIT', 'OFFSET', 'DISTINCT', 'COUNT', 'SUM',
      'AVG', 'MIN', 'MAX', 'AS', 'ON', 'AND', 'OR', 'NOT', 'IN', 'LIKE',
      'BETWEEN', 'IS NULL', 'IS NOT NULL', 'WITH', 'UNION', 'CASE', 'WHEN',
      'THEN', 'ELSE', 'END', 'CAST', 'COALESCE', 'NULLIF',
    ];

    const options = [
      ...keywords.map(k => ({ label: k, type: 'keyword' })),
      ...tableNames.map(t => ({ label: t, type: 'type' })),
    ];

    return { from: word.from, options, filter: true };
  };
}

export function SqlEditor({
  value,
  onChange,
  onRun,
  schema,
  readOnly = false,
  height = '160px',
  placeholder = 'SELECT * FROM …',
  darkMode = true,
}: SqlEditorProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const viewRef      = useRef<EditorView | null>(null);
  const onChangeRef  = useRef(onChange);
  const onRunRef     = useRef(onRun);

  // Keep callbacks current without recreating the editor
  useEffect(() => { onChangeRef.current = onChange; }, [onChange]);
  useEffect(() => { onRunRef.current = onRun; }, [onRun]);

  const initEditor = useCallback(() => {
    if (!containerRef.current) return;

    const completionSource = buildCompletionSource(schema);

    const extensions = [
      history(),
      lineNumbers(),
      highlightActiveLine(),
      keymap.of([
        ...defaultKeymap,
        ...historyKeymap,
        ...completionKeymap,
        indentWithTab,
        {
          key: 'Mod-Enter',
          run: () => { onRunRef.current?.(); return true; },
        },
      ]),
      sql(),
      autocompletion({
        override: completionSource ? [completionSource] : undefined,
        activateOnTyping: true,
      }),
      EditorView.updateListener.of(update => {
        if (update.docChanged && onChangeRef.current) {
          onChangeRef.current(update.state.doc.toString());
        }
      }),
      EditorView.theme({
        '&': { height, fontSize: '13px', borderRadius: '0.75rem', overflow: 'hidden' },
        '.cm-scroller': { overflow: 'auto', fontFamily: "'JetBrains Mono', 'Fira Code', monospace" },
        '.cm-content': { padding: '12px 0' },
        '.cm-line': { padding: '0 12px' },
      }),
      cmPlaceholder(placeholder),
      ...(darkMode
        ? [oneDark]
        : [syntaxHighlighting(defaultHighlightStyle)]),
      ...(readOnly ? [EditorState.readOnly.of(true)] : []),
    ];

    const state = EditorState.create({ doc: value, extensions });
    const view  = new EditorView({ state, parent: containerRef.current });
    viewRef.current = view;
  }, []); // intentionally empty — created once

  useEffect(() => {
    initEditor();
    return () => { viewRef.current?.destroy(); viewRef.current = null; };
  }, []); // mount/unmount only

  // Sync external value changes (e.g. "clear" button) without destroying editor
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const current = view.state.doc.toString();
    if (current !== value) {
      view.dispatch({
        changes: { from: 0, to: current.length, insert: value },
      });
    }
  }, [value]);

  return (
    <div
      ref={containerRef}
      className="rounded-xl overflow-hidden border border-gray-700/60 focus-within:border-blue-500/60 transition-colors"
      style={{ height }}
    />
  );
}
