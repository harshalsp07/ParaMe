/** @jest-environment jsdom */
import fs from 'fs';
import path from 'path';

const WIDGET_PATH = path.resolve(__dirname, '../public/widget.js');

describe('Shadow-DOM embeddable widget.js', () => {
  const source = fs.readFileSync(WIDGET_PATH, 'utf8');

  beforeEach(() => {
    document.body.innerHTML = '';
    const w = window as unknown as { ParaMeWidget?: { destroy?: () => void } };
    w.ParaMeWidget?.destroy?.();
  });

  it('stays lightweight (<= 8 KB raw) and contains zero banned or legacy tokens', () => {
    const bytes = Buffer.byteLength(source, 'utf8');
    expect(bytes).toBeLessThanOrEqual(8192);
    expect(source.toUpperCase()).toContain('#131311');
    expect(source.toUpperCase()).toContain('#FF4A1C');
    expect(source).not.toContain('innerHTML = \'<span>');
  });

  it('mounts Shadow DOM launcher with lazy iframe and full ParaMeWidget API', () => {
    const script = document.createElement('script');
    script.setAttribute('data-twin', 'harshal');
    script.setAttribute('data-domain', 'https://parame.harshalsp.com');
    script.setAttribute('data-theme', 'ceramic');
    script.setAttribute('data-scene', 'monsoon_studio');
    Object.defineProperty(document, 'currentScript', {
      value: script,
      configurable: true,
    });

    // eslint-disable-next-line no-new-func
    new Function(source)();

    const host = document.getElementById('parame-widget-host');
    expect(host).not.toBeNull();
    expect(host?.shadowRoot).not.toBeNull();
    // Lazy: zero iframe before first open
    expect(host?.shadowRoot?.querySelector('iframe')).toBeNull();

    const api = (window as unknown as {
      ParaMeWidget: {
        open: () => void;
        close: () => void;
        toggle: () => void;
        ask: (t: string) => void;
        setScene: (s: string) => void;
        setTheme: (t: string) => void;
        on: (e: string, fn: () => void) => () => void;
        destroy: () => void;
      };
    }).ParaMeWidget;

    expect(api).toBeDefined();
    api.open();
    const iframe = host?.shadowRoot?.querySelector('iframe');
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute('src')).toContain('/embed/harshal?');
    expect(iframe?.getAttribute('src')).toContain('theme=ceramic');
    expect(iframe?.getAttribute('src')).toContain('scene=monsoon_studio');

    api.close();
    expect(host?.shadowRoot?.querySelector('.pm-panel')?.getAttribute('aria-hidden')).toBe('true');

    api.destroy();
    expect(document.getElementById('parame-widget-host')).toBeNull();
  });
});
