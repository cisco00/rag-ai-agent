import { Component, type ReactNode } from 'react';

interface Props { children: ReactNode; /** change this to clear a previous error (e.g. the current view) */ resetKey?: unknown; fullPage?: boolean }
interface State { error: Error | null }

/** Catches render errors so one broken screen never blanks the whole app. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };
  static getDerivedStateFromError(error: Error): State { return { error }; }
  componentDidCatch(error: Error) { console.error('[ui] render error:', error); }
  componentDidUpdate(prev: Props) {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null });
  }
  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
    return (
      <div className={`flex items-center justify-center p-8 ${this.props.fullPage ? 'min-h-screen' : 'min-h-[50vh]'}`}>
        <div role="alert" className="max-w-md text-center space-y-3">
          <h2 className="text-lg font-semibold text-gray-900">
            {offline ? "You're offline" : 'Something went wrong on this screen'}
          </h2>
          <p className="text-sm text-gray-700">
            {offline
              ? 'This screen needs an internet connection. Reconnect and try again. Your data is safe.'
              : 'Your data is safe. Try again, and if it keeps happening, reload the app.'}
          </p>
          <div className="flex justify-center gap-2">
            <button type="button" onClick={() => this.setState({ error: null })}
              className="px-4 py-2 rounded-lg bg-blue-600 text-white text-sm font-medium">Try again</button>
            <button type="button" onClick={() => window.location.reload()}
              className="px-4 py-2 rounded-lg border border-gray-300 text-sm font-medium text-gray-800">Reload app</button>
          </div>
          <details className="text-left text-xs text-gray-600">
            <summary className="cursor-pointer">Technical details</summary>
            <pre className="mt-2 whitespace-pre-wrap break-words">{error.message}</pre>
          </details>
        </div>
      </div>
    );
  }
}
