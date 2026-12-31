import './globals.css';
import type { Metadata, Viewport } from 'next';
import { Archivo, IBM_Plex_Mono } from 'next/font/google';

const archivo = Archivo({
  subsets: ['latin'],
  weight: ['400', '500', '600', '700'],
  variable: '--font-sans',
  display: 'swap',
});

const ibmPlexMono = IBM_Plex_Mono({
  subsets: ['latin'],
  weight: ['400', '500', '600'],
  variable: '--font-mono',
  display: 'swap',
});

export const viewport: Viewport = {
  themeColor: '#131311',
};

const APP_URL = process.env.NEXT_PUBLIC_APP_URL || 'https://parame.harshalsp.com';

export const metadata: Metadata = {
  metadataBase: new URL(APP_URL),
  title: 'ParaMe — Your Interactive 3D Digital Twin',
  description:
    'Turn a portrait and consented voice recordings into a live 3D digital twin that speaks, remembers, and sings in the browser.',
  openGraph: {
    type: 'website',
    siteName: 'ParaMe',
    title: 'ParaMe — Your Interactive 3D Digital Twin',
    description:
      'Turn a portrait and consented voice recordings into a live 3D digital twin that speaks, remembers, and sings in the browser.',
    url: APP_URL,
  },
  twitter: {
    card: 'summary_large_image',
    title: 'ParaMe — Your Interactive 3D Digital Twin',
    description:
      'Turn a portrait and consented voice recordings into a live 3D digital twin that speaks, remembers, and sings in the browser.',
  },
  icons: {
    icon: [{ url: '/favicon.svg?v=2', type: 'image/svg+xml' }],
    shortcut: [{ url: '/favicon.svg?v=2', type: 'image/svg+xml' }],
    apple: [{ url: '/favicon.svg?v=2', type: 'image/svg+xml' }],
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={`dark ${archivo.variable} ${ibmPlexMono.variable}`}
    >
      <head>
        <link rel="icon" href="/favicon.svg?v=2" type="image/svg+xml" />
        <meta name="color-primary" content="#FF4A1C" />
        <meta name="color-background" content="#131311" />
        <script
          dangerouslySetInnerHTML={{
            __html:
              "try{if(localStorage.getItem('parame:theme')==='ceramic'){document.documentElement.setAttribute('data-theme','ceramic');document.documentElement.classList.remove('dark');}}catch(e){}",
          }}
        />
      </head>
      <body className="bg-void text-ink-primary font-sans antialiased min-h-screen">
        <a href="#main-content" className="skip-link">
          Skip to main content
        </a>
        {children}
      </body>
    </html>
  );
}
