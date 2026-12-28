import type { NextConfig } from "next";

// The FastAPI App API. The browser only ever talks to this Next.js origin, and /api/* is
// proxied, so session and CSRF cookies stay same-origin.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` }];
  },
};

export default nextConfig;
