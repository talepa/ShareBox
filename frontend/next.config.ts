import type { NextConfig } from "next";

// The FastAPI App API. The browser only ever talks to this Next.js origin, and /api/* is
// proxied, so session and CSRF cookies stay same-origin.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";
// The gateway, for the guests' web chat (same origin as the page, so no CORS is needed).
const GATEWAY_ORIGIN = process.env.GATEWAY_ORIGIN ?? "http://localhost:8001";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` },
      { source: "/gw/:path*", destination: `${GATEWAY_ORIGIN}/:path*` },
    ];
  },
};

export default nextConfig;
