import type { MetadataRoute } from 'next';

const APP_URL = process.env.NEXT_PUBLIC_APP_URL || 'https://parame.harshalsp.com';

export default function sitemap(): MetadataRoute.Sitemap {
  const routes = ['', '/u/harshal', '/about', '/benchmarks', '/trust', '/docs'];
  return routes.map((route) => ({
    url: `${APP_URL}${route}`,
    changeFrequency: route === '' || route.startsWith('/u/') ? 'daily' : 'weekly',
    priority: route === '' ? 1 : route === '/u/harshal' ? 0.9 : 0.6,
  }));
}
