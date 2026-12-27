/** @jest-environment jsdom */
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { ChatPanel, type ChatMessageItem } from '@/components/twin/ChatPanel';

describe('ChatPanel UX upgrades', () => {
  const baseProps = {
    displayName: 'Harshal',
    inputValue: '',
    onInputChange: jest.fn(),
    onSend: jest.fn(),
    onToggleSpeakReplies: jest.fn(),
    onClose: jest.fn(),
    isStreaming: false,
    speakReplies: false,
  };

  it('uses an auto-growing textarea and renders persona-seeded starter prompts', () => {
    const onSend = jest.fn();
    render(
      <ChatPanel
        {...baseProps}
        onSend={onSend}
        messages={[{ id: 'welcome', sender: 'twin', text: 'Hi!' }]}
        starterPrompts={['Ask about Rust audio', 'Ask about ParaMe']}
      />
    );

    const textarea = screen.getByPlaceholderText(/ask harshal/i);
    expect(textarea.tagName).toBe('TEXTAREA');

    const starter = screen.getByRole('button', { name: 'Ask about Rust audio' });
    fireEvent.click(starter);
    expect(onSend).toHaveBeenCalledWith('Ask about Rust audio');
  });

  it('submits on Enter and leaves Shift+Enter for multiline input', () => {
    const onSend = jest.fn();
    render(
      <ChatPanel
        {...baseProps}
        inputValue="Hello world"
        onSend={onSend}
        messages={[{ id: 'welcome', sender: 'twin', text: 'Hi!' }]}
      />
    );
    const textarea = screen.getByPlaceholderText(/ask harshal/i);
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();

    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
    expect(onSend).toHaveBeenCalledWith('Hello world');
  });

  it('renders inline memory citation chips, feedback buttons, and reset/forget actions', () => {
    const onSelectMemory = jest.fn();
    const onFeedback = jest.fn();
    const onResetSession = jest.fn();
    const onForgetVisitor = jest.fn();
    const messages: ChatMessageItem[] = [
      { id: 'u1', sender: 'user', text: 'Tell me about your renderer' },
      {
        id: 't1',
        sender: 'twin',
        text: 'I built it in **Rust** with `wgpu`.',
        memories: [{ id: 'm1', image_url: null, caption: 'Built Rust renderer in June', date: '2026-06' }],
      },
    ];

    render(
      <ChatPanel
        {...baseProps}
        messages={messages}
        phase="recalling"
        onSelectMemory={onSelectMemory}
        onFeedback={onFeedback}
        onResetSession={onResetSession}
        onForgetVisitor={onForgetVisitor}
      />
    );

    expect(screen.getByTestId('chat-phase-label')).toHaveTextContent('RECALLING');
    expect(screen.getByText('Rust').tagName).toBe('STRONG');
    expect(screen.getByText('wgpu').tagName).toBe('CODE');

    fireEvent.click(screen.getByRole('button', { name: /Built Rust renderer/i }));
    expect(onSelectMemory).toHaveBeenCalledWith(expect.objectContaining({ id: 'm1' }));

    fireEvent.click(screen.getByRole('button', { name: 'Sounds like them' }));
    expect(onFeedback).toHaveBeenCalledWith(messages[1], 'like_me');

    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
    expect(onResetSession).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Forget my chat history' }));
    expect(onForgetVisitor).toHaveBeenCalledTimes(1);
  });

  it('restores unsent draft from localStorage, clears it on submit, neutralizes unsafe link schemes, and shows offline notice', () => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.localStorage.setItem('parame:chat-draft:harshal', 'Recovered offline question');
    const onInputChange = jest.fn();
    const onSend = jest.fn();
    const originalOnLine = navigator.onLine;
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: false });

    try {
      const { rerender } = render(
        <ChatPanel
          {...baseProps}
          onInputChange={onInputChange}
          onSend={onSend}
          messages={[
            {
              id: 't-xss',
              sender: 'twin',
              text: 'Evil [click](javascript:alert(1)) and [safe](https://example.com)',
            },
          ]}
        />
      );

      expect(onInputChange).toHaveBeenCalledWith('Recovered offline question');
      expect(screen.getByText(/draft is saved locally/i)).toBeInTheDocument();
      const anchors = document.querySelectorAll('a');
      expect(anchors).toHaveLength(1);
      expect(anchors[0].getAttribute('href')).toBe('https://example.com/');

      rerender(
        <ChatPanel
          {...baseProps}
          inputValue="Recovered offline question"
          onInputChange={onInputChange}
          onSend={onSend}
          messages={[]}
        />
      );
      fireEvent.keyDown(screen.getByPlaceholderText(/ask harshal/i), { key: 'Enter' });
      // Offline submit queues durably instead of firing immediately and clears draft.
      expect(onSend).not.toHaveBeenCalled();
      expect(screen.getByText(/1 queued message/i)).toBeInTheDocument();
      expect(window.localStorage.getItem('parame:chat-draft:harshal')).toBeNull();
      expect(window.sessionStorage.getItem('parame:chat-draft:harshal')).toBeNull();

      // Reconnecting automatically flushes the queued message once.
      Object.defineProperty(navigator, 'onLine', { configurable: true, value: true });
      fireEvent(window, new Event('online'));
      expect(onSend).toHaveBeenCalledWith('Recovered offline question');
    } finally {
      Object.defineProperty(navigator, 'onLine', { configurable: true, value: originalOnLine });
    }
  });
});
