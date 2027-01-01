import {
  combineOrderedVoiceSegments,
  createVoiceTurnState,
  finalizeActiveVoiceMessages,
  getSegmentOrder,
  isDuplicateRecentFinal,
  mergeUtteranceTexts,
  parseTranscriptionFinalAttr,
  recordRecentFinal,
  upsertVoiceTurnMessage,
  type VoiceCaptionSegment,
} from '@/lib/twin/voice-transcript';
import type { ChatMessageItem } from '@/components/twin/ChatPanel';

describe('voice-transcript', () => {
  test('parseTranscriptionFinalAttr respects lk.transcription_final for visitor and twin', () => {
    expect(parseTranscriptionFinalAttr({ 'lk.transcription_final': 'false' }, 'visitor')).toBe(false);
    expect(parseTranscriptionFinalAttr({}, 'visitor')).toBe(false);
    expect(parseTranscriptionFinalAttr(undefined, 'visitor')).toBe(false);
    expect(parseTranscriptionFinalAttr({ 'lk.transcription_final': 'true' }, 'visitor')).toBe(true);
    expect(parseTranscriptionFinalAttr({ 'lk.transcription_final': true }, 'visitor')).toBe(true);
    expect(parseTranscriptionFinalAttr({ 'lk.transcription_final': 'false' }, 'twin')).toBe(false);
    expect(parseTranscriptionFinalAttr({ 'lk.transcription_final': 'true' }, 'twin')).toBe(true);
  });

  test('replays exact multi-segment Deepgram transcript into ONE clean message', () => {
    const segMap = new Map<string, VoiceCaptionSegment>();
    const turn = createVoiceTurnState();
    turn.speaker = 'visitor';
    turn.messageId = 'vt-visitor-1';

    let messages: ChatMessageItem[] = [
      { id: 'welcome', sender: 'twin', text: 'Hi!' },
    ];

    const push = (id: string, text: string, final: boolean) => {
      const order = getSegmentOrder(turn, id);
      segMap.set(id, { text, start: order, final });
      const combined = combineOrderedVoiceSegments(segMap.values());
      const hasInterim = Array.from(segMap.values()).some((s) => !s.final);
      messages = upsertVoiceTurnMessage(messages, {
        messageId: turn.messageId!,
        speaker: 'visitor',
        text: combined,
        interim: hasInterim,
      });
    };

    push('s1', 'So if', false);
    push('s1', 'So first of all, introduce', false);
    push('s1', 'So first of all, introduce yourself.', false);
    push('s1', 'So first of all, introduce yourself. What are your', true);
    push('s2', 'ideas, and what', false);
    push('s2', 'ideas and what', false);
    push('s2', 'ideas, and what are you really meant to do?', true);
    push('s3', 'So first of all, introduce yourself. What are your ideas, and what are you really meant to do?', true);
    push('s4', 'ideas, and what are you really meant to do?', true);
    push('s5', 'And', false);
    push('s5', 'And what are you told to use.', true);
    push('s6', 'So first of all, introduce yourself. What are your ideas, and what are you really meant to do? And what are you told to use.', true);
    push('s7', 'And what are you told to use.', true);
    push('s8', 'So start', false);
    push('s8', 'Subtract open.', true);
    push('s9', 'So first of all, introduce yourself. What are your ideas, and what are you really meant to do? And what are you told to use. Subtract open.', true);
    push('s10', 'Subtract open.', true);

    expect(messages).toHaveLength(2);
    expect(messages[1]).toEqual({
      id: 'vt-visitor-1',
      sender: 'user',
      source: 'voice',
      streaming: false,
      text: 'So first of all, introduce yourself. What are your ideas, and what are you really meant to do? And what are you told to use. Subtract open.',
    });
  });

  test('mergeUtteranceTexts merges word-boundary suffix-prefix overlaps cleanly', () => {
    expect(
      mergeUtteranceTexts(
        'So first of all what are your',
        'what are your ideas for ParaMe?'
      )
    ).toBe('So first of all what are your ideas for ParaMe?');

    expect(
      mergeUtteranceTexts('Yes.', 'Yes, I agree completely.')
    ).toBe('Yes, I agree completely.');

    expect(
      mergeUtteranceTexts('I think I', 'went home early')
    ).toBe('I think I went home early');
  });

  test('suppresses empty bubbles, marks active voice bubbles final on disconnect, and catches recent duplicate replays', () => {
    const base: ChatMessageItem[] = [];
    expect(
      upsertVoiceTurnMessage(base, {
        messageId: 'vt-1',
        speaker: 'visitor',
        text: '   ',
        interim: false,
      })
    ).toBe(base);

    const streaming = upsertVoiceTurnMessage(base, {
      messageId: 'vt-1',
      speaker: 'visitor',
      text: 'Hello there',
      interim: true,
    });
    expect(streaming[0].streaming).toBe(true);
    const finalized = finalizeActiveVoiceMessages(streaming);
    expect(finalized[0].streaming).toBe(false);

    const turn = createVoiceTurnState();
    recordRecentFinal(turn, 'visitor', 'What are your ideas and what are you meant to do?');
    expect(isDuplicateRecentFinal(turn, 'visitor', 'what are you meant to do')).toBe(true);
    expect(isDuplicateRecentFinal(turn, 'twin', 'what are you meant to do')).toBe(false);
    expect(isDuplicateRecentFinal(turn, 'visitor', 'Something brand new')).toBe(false);
  });
});
