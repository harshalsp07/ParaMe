/**
 * @jest-environment jsdom
 */
import React from 'react';
import { render, fireEvent, act } from '@testing-library/react';
import AvaturnCreator from '@/components/AvaturnCreator';
import { selectVoiceAbModels, type VoiceModelRecord } from '@/lib/api';
import { evaluateFaceQa } from '@/lib/twin/face-qa';

function makeModel(overrides: Partial<VoiceModelRecord>): VoiceModelRecord {
  return {
    id: overrides.id ?? 'm1',
    tier: overrides.tier ?? 't1_ref',
    provider: overrides.provider ?? 'modal',
    version: overrides.version ?? 1,
    r2_key: overrides.r2_key ?? 'voice/alice/v1/ref.wav',
    ref_id: overrides.ref_id ?? null,
    status: overrides.status ?? 'ready',
    metrics: overrides.metrics ?? {},
    preview_url: overrides.preview_url ?? null,
    preview_urls: overrides.preview_urls ?? {},
    active: overrides.active ?? false,
    created_at: overrides.created_at ?? null,
  };
}

describe('Task 23 review fixes', () => {
  test('AvaturnCreator rejects spoofed origins and non-https URLs, accepts valid origin + https', () => {
    const onExported = jest.fn();
    render(<AvaturnCreator onAvatarExported={onExported} />);

    // Untrusted origin with attacker URL must be ignored
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: 'https://attacker.example',
          data: {
            source: 'avaturn',
            eventName: 'v2.avatar.exported',
            url: 'https://attacker.example/evil.glb',
          },
        })
      );
    });
    expect(onExported).not.toHaveBeenCalled();

    // Correct origin with non-https URL must be ignored
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: 'https://demo.avaturn.me',
          data: {
            source: 'avaturn',
            eventName: 'v2.avatar.exported',
            url: 'http://demo.avaturn.me/avatar.glb',
          },
        })
      );
    });
    expect(onExported).not.toHaveBeenCalled();

    // Correct origin with javascript: URL must be ignored
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: 'https://demo.avaturn.me',
          data: {
            source: 'avaturn',
            eventName: 'v2.avatar.exported',
            url: 'javascript:alert(1)',
          },
        })
      );
    });
    expect(onExported).not.toHaveBeenCalled();

    // Open iframe and verify mismatched event.source is rejected, then valid source + origin + https succeeds
    fireEvent.click(document.querySelector('button')!);
    const iframe = document.querySelector('iframe') as HTMLIFrameElement;
    expect(iframe).not.toBeNull();

    // Mismatched source window rejected even if origin matches
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: 'https://demo.avaturn.me',
          source: window,
          data: {
            source: 'avaturn',
            eventName: 'v2.avatar.exported',
            url: 'https://models.avaturn.me/spoofed.glb',
          },
        })
      );
    });
    expect(onExported).not.toHaveBeenCalled();

    // Valid source matching iframe.contentWindow + exact origin + https URL accepted
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: 'https://demo.avaturn.me',
          source: iframe.contentWindow,
          data: {
            source: 'avaturn',
            eventName: 'v2.avatar.exported',
            url: 'https://models.avaturn.me/alice.glb',
          },
        })
      );
    });
    expect(onExported).toHaveBeenCalledTimes(1);
    expect(onExported).toHaveBeenCalledWith('https://models.avaturn.me/alice.glb');
  });

  test('selectVoiceAbModels prefers t1_ref over seed_vc_ref and never uses onnx preview_url for T2', () => {
    // Sorted alphabetically by tier like backend ORDER BY version DESC, tier ASC
    const models: VoiceModelRecord[] = [
      makeModel({
        id: 'sing',
        tier: 'seed_vc_ref',
        version: 2,
        preview_url: 'https://r2.example/singing.wav',
      }),
      makeModel({
        id: 'speech',
        tier: 't1_ref',
        version: 2,
        preview_url: 'https://r2.example/speech_ref.wav',
      }),
      makeModel({
        id: 'piper-no-preview',
        tier: 't2_piper',
        version: 2,
        r2_key: 'voice/alice/v2/model.onnx',
        preview_url: 'https://r2.example/model.onnx',
        preview_urls: {},
      }),
    ];

    const selected = selectVoiceAbModels(models);
    expect(selected.t1Model?.id).toBe('speech');
    expect(selected.t1Url).toBe('https://r2.example/speech_ref.wav');
    expect(selected.t2Model?.id).toBe('piper-no-preview');
    expect(selected.t2Url).toBeNull();

    // When T2 does have a preview_urls.b audio sample, use it
    const withT2Audio = selectVoiceAbModels([
      makeModel({
        id: 'piper-with-preview',
        tier: 't2_piper',
        version: 2,
        r2_key: 'voice/alice/v2/model.onnx',
        preview_url: 'https://r2.example/model.onnx',
        preview_urls: { b: 'https://r2.example/piper_preview.wav' },
      }),
    ]);
    expect(withT2Audio.t2Url).toBe('https://r2.example/piper_preview.wav');
  });

  test('evaluateFaceQa rejects closed eyes so reticle gate matches Build button state', () => {
    const closedEyes = evaluateFaceQa({
      faceCount: 1,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      sharpness: 150,
      exposure: 128,
      eyeOpenness: 0.2,
    });
    expect(closedEyes.ok).toBe(false);
    expect(closedEyes.warnings.some((w) => /eye/i.test(w))).toBe(true);
  });
});
