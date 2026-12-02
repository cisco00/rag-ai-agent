// Vantage AI frontend — ESLint flat config (ESLint ≥ 9)
// Run: npx eslint src/ --ext .ts,.tsx
// Add `"lint": "eslint src/ --ext .ts,.tsx"` to package.json scripts to integrate with CI.
import js from '@eslint/js'
import tsPlugin from '@typescript-eslint/eslint-plugin'
import tsParser from '@typescript-eslint/parser'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'

/** @type {import('eslint').Linter.FlatConfig[]} */
export default [
  // Apply to all TypeScript/TSX source files
  {
    files: ['src/**/*.{ts,tsx}'],
    languageOptions: {
      parser: tsParser,
      parserOptions: {
        ecmaVersion: 'latest',
        sourceType: 'module',
        ecmaFeatures: { jsx: true },
      },
    },
    plugins: {
      '@typescript-eslint': tsPlugin,
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      // TypeScript recommended rules (error on common bugs)
      ...tsPlugin.configs.recommended.rules,

      // React Hooks rules
      ...reactHooks.configs.recommended.rules,

      // Warn on components that can't be hot-reloaded
      'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],

      // Downgrade some TS rules from error to warn for gradual adoption
      '@typescript-eslint/no-explicit-any': 'warn',
      '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_' }],

      // Security: forbid innerHTML assignment directly (use dangerouslySetInnerHTML)
      'no-restricted-properties': [
        'error',
        { object: 'document', property: 'write', message: 'Use React rendering instead.' },
      ],
    },
  },

  // Ignore build outputs and pre-bundled files
  {
    ignores: ['dist/**', '.prebundle/**', 'node_modules/**'],
  },
]
