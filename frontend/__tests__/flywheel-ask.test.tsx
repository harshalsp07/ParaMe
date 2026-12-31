/** @jest-environment jsdom */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { api, API_BASE, toStreamEvent, type FlywheelAskResponse } from '@/lib/api';
import { ChatPanel, type ChatMessageItem } from '@/components/twin/ChatPanel';

function makeResponse(body: unknown, status = 200) {
  const textBody = typeof body === 'string' ? body : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => (typeof body === 'string' ? JSON.parse(body) : body),
    text: async () => textBody,
  } as unknown as Response;
}

describe('flywheel escalation (Ask the Real Me)', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    jest.clearAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  describe('toStreamEvent flywheel_offer parsing', () => {
    it('parses a valid flywheel_offer event and trims whitespace', () => {
      expect(
        toStreamEvent(
          'flywheel_offer',
          JSON.stringify({
            question_draft: '  What camera lens do you prefer?  ',
            prompt: '  Not sure — ask the real Harshal?  ',
          })
        )
      ).toEqual({
        type: 'flywheel_offer',
        question_draft: 'What camera lens do you prefer?',
        prompt: 'Not sure — ask the real Harshal?',
      });
    });

    it('keeps empty prompt safe when omitted while returning null for missing question_draft or bad JSON', () => {
      expect(
        toStreamEvent(
          'flywheel_offer',
          JSON.stringify({ question_draft: 'Favorite hike?' })
        )
      ).toEqual({
        type: 'flywheel_offer',
        question_draft: 'Favorite hike?',
        prompt: '',
      });

      expect(toStreamEvent('flywheel_offer', JSON.stringify({ prompt: 'Ask?' }))).toBeNull();
      expect(
        toStreamEvent('flywheel_offer', JSON.stringify({ question_draft: '   ' }))
      ).toBeNull();
      expect(
        toStreamEvent('flywheel_offer', JSON.stringify({ question_draft: 123 }))
      ).toBeNull();
      expect(toStreamEvent('flywheel_offer', '{not-json')).toBeNull();
    });
  });

  describe('api.flywheel.ask', () => {
    it('POSTs public ask payload without auth header and returns queued / already_queued shapes', async () => {
      const queuedRes: FlywheelAskResponse = {
        status: 'queued',
        question_id: 'q-101',
        display_name: 'Harshal',
      };
      const alreadyQueuedRes: FlywheelAskResponse = {
        status: 'already_queued',
        question_id: 'q-101',
        display_name: 'Harshal',
      };

      const fetchMock = jest
        .fn()
        .mockResolvedValueOnce(makeResponse(queuedRes, 201))
        .mockResolvedValueOnce(makeResponse(alreadyQueuedRes, 200));
      global.fetch = fetchMock;

      const first = await api.flywheel.ask({
        persona_handle: 'harshal',
        question: 'When are you visiting Kyoto next?',
      });
      expect(first).toEqual({ data: queuedRes, error: null });
      expect(fetchMock).toHaveBeenNthCalledWith(
        1,
        `${API_BASE}/api/flywheel/ask`,
        expect.objectContaining({
          method: 'POST',
          credentials: 'include',
          body: JSON.stringify({
            persona_handle: 'harshal',
            question: 'When are you visiting Kyoto next?',
          }),
        })
      );
      const firstHeaders = fetchMock.mock.calls[0][1].headers as Record<string, string>;
      expect(firstHeaders.Authorization).toBeUndefined();

      const second = await api.flywheel.ask({
        persona_handle: 'harshal',
        question: 'When are you visiting Kyoto next?',
        turnstile_token: 'tok-abc',
        visitor_id: 'vis-9',
      });
      expect(second).toEqual({ data: alreadyQueuedRes, error: null });
      expect(JSON.parse(fetchMock.mock.calls[1][1].body as string)).toEqual({
        persona_handle: 'harshal',
        question: 'When are you visiting Kyoto next?',
        turnstile_token: 'tok-abc',
        visitor_id: 'vis-9',
      });
    });
  });

  describe('ChatPanel inline escalation row', () => {
    const baseProps = {
      displayName: 'Harshal',
      personaHandle: 'harshal',
      inputValue: '',
      onInputChange: jest.fn(),
      onSend: jest.fn(),
      onToggleSpeakReplies: jest.fn(),
      onClose: jest.fn(),
      isStreaming: false,
      speakReplies: false,
    };

    const offerMessage: ChatMessageItem = {
      id: 't-offer',
      sender: 'twin',
      text: "I don't have a note on that yet.",
      flywheelOffer: {
        question_draft: 'What camera lens do you use for street shots?',
        prompt: 'Want to ask the real Harshal directly?',
      },
    };

    it('transitions idle → sending… → queued confirmation', async () => {
      let resolveAsk!: (val: { data: FlywheelAskResponse | null; error: string | null }) => void;
      const askSpy = jest.spyOn(api.flywheel, 'ask').mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveAsk = resolve;
          })
      );

      render(<ChatPanel {...baseProps} messages={[offerMessage]} />);

      expect(screen.getByText('Want to ask the real Harshal directly?')).toBeInTheDocument();
      const askBtn = screen.getByRole('button', { name: 'Ask real Harshal' });
      fireEvent.click(askBtn);

      await waitFor(() => {
        const sendingBtn = screen.getByRole('button', { name: 'Sending…' });
        expect(sendingBtn).toBeDisabled();
      });

      expect(askSpy).toHaveBeenCalledWith({
        persona_handle: 'harshal',
        question: 'What camera lens do you use for street shots?',
        turnstile_token: undefined,
      });

      resolveAsk({
        data: { status: 'queued', question_id: 'q-1', display_name: 'Harshal' },
        error: null,
      });

      await waitFor(() => {
        expect(screen.getByRole('status')).toHaveTextContent(
          'Sent to Harshal — they can answer in their vault.'
        );
      });
    });

    it('shows already_queued state when duplicate question was submitted', async () => {
      jest.spyOn(api.flywheel, 'ask').mockResolvedValueOnce({
        data: { status: 'already_queued', question_id: 'q-2', display_name: 'Harshal' },
        error: null,
      });

      render(
        <ChatPanel
          {...baseProps}
          messages={[
            {
              ...offerMessage,
              id: 't-dup',
              flywheelOffer: { question_draft: 'Same question?', prompt: '' },
            },
          ]}
        />
      );

      expect(
        screen.getByText('Not sure on that one — ask the real Harshal?')
      ).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'Ask real Harshal' }));

      await waitFor(() => {
        expect(screen.getByRole('status')).toHaveTextContent(
          "Already in Harshal's queue."
        );
      });
    });

    it('surfaces clean inline error on failure and lets the visitor retry', async () => {
      const askSpy = jest
        .spyOn(api.flywheel, 'ask')
        .mockResolvedValueOnce({
          data: null,
          error: JSON.stringify({ detail: 'Verification required before submitting.' }),
        })
        .mockResolvedValueOnce({
          data: { status: 'queued', question_id: 'q-3', display_name: 'Harshal' },
          error: null,
        });

      render(<ChatPanel {...baseProps} messages={[offerMessage]} />);

      fireEvent.click(screen.getByRole('button', { name: 'Ask real Harshal' }));

      await waitFor(() => {
        expect(screen.getByRole('alert')).toHaveTextContent(
          'Verification required before submitting.'
        );
      });

      fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

      await waitFor(() => {
        expect(screen.getByRole('status')).toHaveTextContent(
          'Sent to Harshal — they can answer in their vault.'
        );
      });
      expect(askSpy).toHaveBeenCalledTimes(2);
    });
  });
});
