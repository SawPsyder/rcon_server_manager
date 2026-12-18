import http from "node:http";

import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Why the proxy needs an explicit agent
// -------------------------------------
// http-proxy (what Vite's `server.proxy` is built on) defaults to
// `agent: false`, and when there is no agent it *forces* `Connection: close`
// on every request it forwards. uvicorn honours that and closes the socket the
// moment the response is written. On Windows that close frequently arrives at
// the proxy as an RST rather than a clean FIN, so the proxy read fails with
// ECONNRESET - measured at ~20-25% of requests during a page-load burst.
//
// Vite turns a proxy error into a 500, or - if response headers were already
// forwarded - the browser's own connection dies and the app sees
// `TypeError: Failed to fetch`. That is the "random Failed to fetch" on the
// dev server. It also made every /api call a fresh TCP connection on BOTH
// hops, because http-proxy passes the upstream `Connection: close` straight
// through to the browser.
//
// A pooled keep-alive agent removes the churn: sockets are reused, uvicorn
// stops closing after each response, and the resets go away.
//
// `timeout` (idle eviction for pooled sockets) must stay BELOW uvicorn's
// --timeout-keep-alive, which scripts/dev.ps1 sets to 75s. If the server
// retired a socket first, reuse would race its close and the resets would
// come back in a new disguise.
const apiKeepAlive = new http.Agent({
  keepAlive: true,
  keepAliveMsecs: 1_000,
  maxSockets: 64,
  timeout: 30_000,
});

export default defineConfig({
  plugins: [
    react(),
    {
      // Node closes idle keep-alive sockets after 5s. Now that the browser hop
      // is keep-alive again, the app's polling fetches (10s by default) reuse
      // pooled sockets, and a poll landing exactly on Node's close shows up as
      // ERR_CONNECTION_RESET. Outlast the polls instead. headersTimeout has to
      // stay above keepAliveTimeout.
      name: "dev-server-keepalive",
      configureServer(server) {
        if (!server.httpServer || !("keepAliveTimeout" in server.httpServer)) return;
        server.httpServer.keepAliveTimeout = 75_000;
        server.httpServer.headersTimeout = 80_000;
      },
    },
  ],
  server: {
    port: Number(process.env.SSM_DEV_UI_PORT || 5173),
    strictPort: true,
    proxy: {
      "/api": {
        target: `http://127.0.0.1:${Number(process.env.SSM_DEV_API_PORT || 8080)}`,
        changeOrigin: true,
        agent: apiKeepAlive,
        configure(proxy) {
          // http-proxy copies the browser's request headers verbatim, so a
          // client that asks for `Connection: close` on the browser hop drags
          // the upstream hop down with it and we are back to a socket close
          // (and a Windows RST) per request. Connection is hop-by-hop - it is
          // ours to set, not the browser's to dictate.
          proxy.on("proxyReq", (proxyReq) => {
            proxyReq.setHeader("connection", "keep-alive");
          });
        },
      },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
