/** @type {import('next').NextConfig} */
const nextConfig = {
  outputFileTracingRoot: import.meta.dirname,
  devIndicators: false,
  async rewrites() {
    // BFF: proxy API to FastAPI so cookies stay same-origin (WS connects direct).
    return [
      { source: "/api/v1/:path*", destination: "http://localhost:8020/api/v1/:path*" },
    ];
  },
};

export default nextConfig;
