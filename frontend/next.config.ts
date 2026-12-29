import type { NextConfig } from "next";

// The FastAPI App API. The browser only ever talks to this Next.js origin, and /api/* is
// proxied, so session and CSRF cookies stay same-origin. (In the Docker deployment, Caddy
// routes /api and /gw itself, so these rewrites are only used in local runs.)
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";
// The gateway, for the guests' web chat (same origin as the page, so no CORS is needed).
const GATEWAY_ORIGIN = process.env.GATEWAY_ORIGIN ?? "http://localhost:8001";

const isDev = process.env.NODE_ENV === "development";

// Pages are prerendered, so scripts can't carry a per-request nonce and 'unsafe-inline' is needed.
// The rest still limits damage: nothing loads from or sends data to other sites, and no one can
// put ShareBox in a frame.
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self'",
  `connect-src 'self'${isDev ? " ws:" : ""}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  // The Docker image sets this to get a small self-contained server.
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: CSP },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          // Invite links hold a token, so never send page addresses to other sites.
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` },
      { source: "/gw/:path*", destination: `${GATEWAY_ORIGIN}/:path*` },
    ];
  },
};

export default nextConfig;
