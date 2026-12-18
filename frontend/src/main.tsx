
  import { createRoot } from "react-dom/client";
  import { ErrorBoundary } from "./app/components/ErrorBoundary";
  import App from "./app/App.tsx";
  import "./styles/index.css";
  import { initTheme } from "./lib/theme";

  initTheme();

  createRoot(document.getElementById("root")!).render(
    <ErrorBoundary fullPage>
      <App />
    </ErrorBoundary>
  );

// Vite fires this when a preloaded chunk 404s after a redeploy; reload once to get fresh assets.
window.addEventListener('vite:preloadError', () => {
  try {
    if (sessionStorage.getItem('vela_chunk_reload') === '1') return;
    sessionStorage.setItem('vela_chunk_reload', '1');
  } catch { /* ignore */ }
  window.location.reload();
});
