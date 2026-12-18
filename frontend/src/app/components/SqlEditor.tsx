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
import { EditorState } from '@codemirror/state';
import { EditorView, keymap, placeholder as cmPlaceholder, lineNumbers, highlightActiveLine } from '@codemirror/view';
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { sql } from '@codemirror/lang-sql';
import {
  autocompletion, completionKeymap, acceptCompletion, snippetCompletion,
  CompletionContext, CompletionResult, Completion,
} from '@codemirror/autocomplete';
import { oneDark } from '@codemirror/theme-one-dark';
import { syntaxHighlighting, defaultHighlightStyle } from '@codemirror/language';
import { suggest, SqlSchema, Suggestion } from '../../lib/sqlComplete';

export type { SqlSchema };

interface SqlEditorProps {
  value: string;
  onChange?: (value: string) => void;
  onRun?: () => void;
  schema?: SqlSchema;
  readOnly?: boolean;
  height?: string;
  /** Grow with the content (up to maxHeight) instead of using a fixed height. */
  autoHeight?: boolean;
  minHeight?: string;
  maxHeight?: string;
  placeholder?: string;
  darkMode?: boolean;
  /** Also run on Shift+Enter (notebook convention). */
  runOnShiftEnter?: boolean;
  className?: string;
}

function toCompletion(o: Suggestion): Completion {
  if (o.snippet) {
    return snippetCompletion(o.snippet, { label: o.label, type: o.type, detail: o.detail, boost: o.boost });
  }
  return { label: o.label, type: o.type, detail: o.detail, apply: o.apply, boost: o.boost };
}

/** Completion source that reads the *current* schema on every call (it may load after the editor is created). */
function buildCompletionSource(getSchema: () => SqlSchema | undefined) {
  return (ctx: CompletionContext): CompletionResult | null => {
    const res = suggest(getSchema(), ctx.state.doc.toString(), ctx.pos, ctx.explicit);
    if (!res) return null;
    return {
      from: res.from,
      options: res.options.map(toCompletion),
      validFor: /^"?[\w]*$/,
    };
  };
}

export function SqlEditor({
  value,
  onChange,
  onRun,
  schema,
  readOnly = false,
  height = '160px',
  autoHeight = false,
  minHeight = '84px',
  maxHeight = '420px',
  placeholder = 'SELECT * FROM …',
  darkMode = true,
  runOnShiftEnter = false,
  className,
}: SqlEditorProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const viewRef      = useRef<EditorView | null>(null);
  const onChangeRef  = useRef(onChange);
  const onRunRef     = useRef(onRun);
  const schemaRef    = useRef(schema);

  // Keep callbacks and schema current without recreating the editor
  useEffect(() => { onChangeRef.current = onChange; }, [onChange]);
  useEffect(() => { onRunRef.current = onRun; }, [onRun]);
  useEffect(() => { schemaRef.current = schema; }, [schema]);

  const initEditor = useCallback(() => {
    if (!containerRef.current) return;

    const runKey = () => { onRunRef.current?.(); return true; };

    const extensions = [
      history(),
      lineNumbers(),
      highlightActiveLine(),
      keymap.of([
        { key: 'Mod-Enter', run: runKey },
        ...(runOnShiftEnter ? [{ key: 'Shift-Enter', run: runKey }] : []),
        { key: 'Tab', run: acceptCompletion },        // Tab accepts the highlighted suggestion
        ...completionKeymap,
        ...defaultKeymap,
        ...historyKeymap,
        indentWithTab,
      ]),
      sql(),
      autocompletion({
        override: [buildCompletionSource(() => schemaRef.current)],
        activateOnTyping: true,
        icons: true,
        maxRenderedOptions: 60,
      }),
      EditorView.updateListener.of(update => {
        if (update.docChanged && onChangeRef.current) {
          onChangeRef.current(update.state.doc.toString());
        }
      }),
      EditorView.theme({
        '&': autoHeight
          ? { minHeight, maxHeight, fontSize: '13px' }
          : { height, fontSize: '13px', borderRadius: '0.75rem', overflow: 'hidden' },
        '.cm-scroller': { overflow: 'auto', fontFamily: "'JetBrains Mono', 'Fira Code', monospace" },
        '.cm-content': { padding: '12px 0' },
        '.cm-line': { padding: '0 12px' },
        '.cm-tooltip.cm-tooltip-autocomplete': { fontSize: '12px' },
        '.cm-completionDetail': { marginLeft: '1em', opacity: 0.6, fontStyle: 'normal' },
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
      className={className ?? 'rounded-xl overflow-hidden border border-gray-700/60 focus-within:border-blue-500/60 transition-colors'}
      style={autoHeight ? undefined : { height }}
    />
  );
}
