/** @type {import('next').NextConfig} */
import path from 'path';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const nextConfig = {
  reactStrictMode: false,
  images: {
    remotePatterns: [
      { protocol: 'https', hostname: '**' }
    ]
  },
  async headers() {
    return [
      {
        source: '/:path*',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
          { key: 'Permissions-Policy', value: 'camera=(self), microphone=(self), geolocation=()' },
        ],
      },
    ];
  },
  webpack: (config) => {
    config.externals = [...(config.externals || []), { canvas: 'canvas' }];
    config.resolve.alias = {
      ...(config.resolve.alias || {}),
      '@': path.resolve(__dirname, '.'),
    };
    // Exclude onnxruntime-web's 28.2 MiB JSEP WASM binary from emitted static assets
    // (exceeds Cloudflare Workers 25 MiB limit); loaded from pinned jsDelivr CDN in worker.
    config.module.rules.push({
      test: /ort-wasm-simd-threaded\.jsep\.wasm$/,
      type: 'asset/resource',
      generator: { emit: false },
    });
    // @sparkjsdev/spark embeds its sorter WASM as `new URL("data:application/wasm;base64,...", import.meta.url)`.
    // Next.js's built-in asset rule adds `generator.filename`, which Webpack 5 rejects on inline data URIs.
    config.module.rules.push({
      test: /\.js$/,
      include: /[\\/]node_modules[\\/]@sparkjsdev[\\/]spark[\\/]/,
      parser: {
        url: false,
      },
    });
    return config;
  }
};

export default nextConfig;
