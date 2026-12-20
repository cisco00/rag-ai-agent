import { defineConfig } from 'vite'
import path from 'path'
import fs from 'fs'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { buildSync } from 'esbuild'

// ---------------------------------------------------------------------------
// Pre-bundle recharts with esbuild to eliminate ESM circular-dep TDZ.
//
// recharts' modules have circular dependencies that cause Rollup to emit
// live-binding getter functions for exports that are still in the temporal
// dead zone (TDZ) on the first React render tick.  The exact module order
// — and therefore which builds fail — varies by Node.js version and OS,
// so the same source produces a working bundle on Node 22 / macOS and a
// crashing one on Node 18 / Alpine Linux (Railway).
//
// esbuild resolves circular refs without TDZ: it uses plain variable
// assignment, not `const`.  We pre-bundle recharts (and all its d3 deps)
// into a single flat ESM file at .prebundle/recharts.js and alias the
// 'recharts' import to that file so Rollup sees no circular deps at all.
// ---------------------------------------------------------------------------
const prebundleDir = path.resolve(__dirname, '.prebundle')
const rechartsBundlePath = path.join(prebundleDir, 'recharts.js')

fs.mkdirSync(prebundleDir, { recursive: true })
buildSync({
  // Use the ESM entry — esbuild handles its circular deps correctly.
  entryPoints: [path.resolve(__dirname, 'node_modules/recharts/es6/index.js')],
  bundle: true,
  format: 'esm',
  outfile: rechartsBundlePath,
  // Keep react + react-dom external so they come from Vite's own bundle.
  // Bundle everything else (d3-*, react-is, prop-types, …) into one file.
  external: ['react', 'react-dom', 'react/jsx-runtime'],
  platform: 'browser',
  target: ['es2020'],
  logLevel: 'warning',
})

// A trailing slash in VITE_API_URL ("https://api.example.com/") used to produce requests to
// "//path" which the server rejected (405). Strip it once here so every screen is safe.
const apiUrlFromEnv = (process.env.VITE_API_URL || '').trim().replace(/\/+$/, '')

export default defineConfig({
  define: apiUrlFromEnv ? { 'import.meta.env.VITE_API_URL': JSON.stringify(apiUrlFromEnv) } : {},
  plugins: [
    // The React and Tailwind plugins are both required for Make, even if
    // Tailwind is not being actively used – do not remove them
    react(),
    tailwindcss(),
  ],
  resolve: {
    alias: {
      // Alias @ to the src directory
      '@': path.resolve(__dirname, './src'),
      // Point 'recharts' at the esbuild-pre-bundled file (TDZ-free).
      'recharts': rechartsBundlePath,
    },
  },

  // File types to support raw imports. Never add .css, .tsx, or .ts files to this.
  assetsInclude: ['**/*.svg', '**/*.csv'],

  build: {
    rollupOptions: {
      output: {
        // Split heavy third-party libraries into separate lazily-loaded chunks so the
        // initial JS payload is smaller.  Each chunk is only downloaded when the
        // route/component that needs it is first rendered.
        manualChunks(id) {
          // React Flow (ER diagram) — loaded only on Schema Diagram view
          if (id.includes('node_modules/@xyflow')) return 'vendor-reactflow'
          // xlsx — loaded only on file import/export
          if (id.includes('node_modules/xlsx')) return 'vendor-xlsx'
          // Recharts pre-bundled by esbuild
          if (id.includes('.prebundle/recharts')) return 'vendor-recharts'
          // CodeMirror — loaded only on SQL editor / notebook views
          if (id.includes('node_modules/@codemirror') || id.includes('node_modules/codemirror')) return 'vendor-codemirror'
          // Heavy AI/ML libs
          if (id.includes('node_modules/compromise') || id.includes('node_modules/natural')) return 'vendor-nlp'
          // Date/time utilities
          if (id.includes('node_modules/date-fns') || id.includes('node_modules/dayjs') || id.includes('node_modules/luxon')) return 'vendor-date'
          // Everything else (React, UI kits, icons) stays under Rollup's own
          // chunking: a catch-all vendor chunk caused a React load-order cycle
          // (blank page: "reading 'forwardRef'").
        },
      },
    },
  },
})
