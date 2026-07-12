/** @type {import('next').NextConfig} */
import { fileURLToPath } from "node:url";

const apiBase = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
const projectRoot = fileURLToPath(new URL(".", import.meta.url));

const nextConfig = {
  reactStrictMode: true,
  outputFileTracingRoot: projectRoot,
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${apiBase}/api/v1/:path*` }];
  },
};

export default nextConfig;
