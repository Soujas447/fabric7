/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  transpilePackages: ["three"],
  // Fabric7 never uses next/image; switching the optimizer off removes the /_next/image attack surface.
  images: { unoptimized: true },
};

export default nextConfig;
