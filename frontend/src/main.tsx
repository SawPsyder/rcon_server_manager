import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "./styles.css";

// An open tab may still reference an old page bundle after an upgrade.
// Let the user reload the latest HTML without an automatic reload loop.
class PageBoundary extends React.Component<React.PropsWithChildren> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="center-screen" role="alert">
        <h1>Couldn’t open this page</h1>
        <p className="muted">Check your connection and reload to get the latest version.</p>
        <button className="btn primary" onClick={() => window.location.reload()}>
          Reload page
        </button>
      </main>
    );
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <PageBoundary>
        <App />
      </PageBoundary>
    </BrowserRouter>
  </React.StrictMode>
);
