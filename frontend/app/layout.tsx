import './globals.css';
import type { Metadata } from 'next';
import { Archivo, IBM_Plex_Mono } from 'next/font/google';
import { ClerkProvider } from '@clerk/nextjs';
import { dark } from '@clerk/themes';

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

export const metadata: Metadata = {
  title: 'ParaMe — Omnichannel AI Persona & 3D Digital Twin',
  description:
    'Create your photorealistic 3D digital twin with cloned voice, multimodal memory RAG, and omnichannel WebRTC calling.',
  icons: {
    icon: [{ url: '/favicon.svg', type: 'image/svg+xml' }],
    apple: [{ url: '/favicon.svg', type: 'image/svg+xml' }],
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const clerkPubKey =
    process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY || 'pk_test_Y2xlcmsuaGVyby5kZXYk';

  return (
    <ClerkProvider
      publishableKey={clerkPubKey}
      appearance={{
        baseTheme: dark,
        variables: {
          colorPrimary: '#FF4A1C',
          colorBackground: '#131311',
          colorInputBackground: '#1B1B18',
          colorInputText: '#F2EFE6',
          colorText: '#F2EFE6',
          colorTextSecondary: '#A3A096',
          borderRadius: '10px',
          fontFamily: 'var(--font-sans), Archivo, sans-serif',
        },
        elements: {
          card: 'bg-chassis border border-hairline rounded-[14px] shadow-none',
          formButtonPrimary:
            'bg-signal hover:bg-signal-hover text-signal-ink font-semibold rounded-[10px] transition-colors duration-150 ease-detent',
          headerTitle: 'text-ink-primary font-semibold text-lg',
          headerSubtitle: 'text-ink-secondary text-xs',
          socialButtonsBlockButton:
            'border border-strong hover:bg-raised text-ink-primary rounded-[10px] transition-colors duration-150 ease-detent',
          formFieldInput:
            'bg-well border border-hairline focus:border-signal text-ink-primary rounded-[10px]',
          footerActionLink: 'text-signal hover:text-signal-hover font-medium',
        },
      }}
    >
      <html lang="en" className={`dark ${archivo.variable} ${ibmPlexMono.variable}`}>
        <head>
          <link rel="icon" href="/favicon.svg" type="image/svg+xml" />
        </head>
        <body className="bg-void text-ink-primary font-sans antialiased min-h-screen">
          {children}
        </body>
      </html>
    </ClerkProvider>
  );
}
