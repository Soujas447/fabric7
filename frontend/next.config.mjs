import { fileURLToPath } from "node:url";

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  transpilePackages: ["three"],
  // Fabric7 never uses next/image; switching the optimizer off removes the /_next/image attack surface.
  images: { unoptimized: true },
  // This folder is the project root, even if a parent folder happens to hold another lockfile.
  turbopack: { root: fileURLToPath(new URL(".", import.meta.url)) },
};

export default nextConfig;
