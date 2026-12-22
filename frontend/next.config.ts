import type { NextConfig } from "next";

const isDev = process.env.NODE_ENV === "development";
const devApiUrl = (process.env.HC_DEV_API_URL || "http://localhost:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  // In production Caddy routes /api/* to the backend on the same origin.
  // In local development only, proxy /api/* to the backend ourselves.
  async rewrites() {
    if (!isDev) return [];
    return [{ source: "/api/:path*", destination: `${devApiUrl}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "X-Frame-Options", value: "SAMEORIGIN" },
        ],
      },
    ];
  },
};

export default nextConfig;
