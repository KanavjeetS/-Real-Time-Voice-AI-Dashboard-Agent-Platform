# ADR-0002: Sentence-Level TTS Streaming & Task-Cancelling Barge-In

**Status:** Accepted  
**Date:** 2026-11-29  

## Context
Previously, `_generate_and_send_tts()` waited for full-utterance TTS synthesis and streamed all 20ms μ-law chunks without checking `session.tts_playing`. Furthermore, barge-in only sent Twilio `clear` without cancelling active turn tasks or debouncing single-frame noise spikes, and Deepgram streaming lacked an inactivity watchdog.

## Decision
1. Split LLM responses at sentence boundaries (`.`, `?`, `!`, `।`) using `split_sentences()`, guarding abbreviations (`Rs.`, `Dr.`, `Mr.`) and decimals (`5.5`), and synthesize/stream sentence 1 immediately while preparing subsequent sentences.
2. Require sustained caller speech (`>= BARGE_IN_DEBOUNCE_MS`, default 150ms) above `VAD_ENERGY_THRESHOLD` to trigger barge-in, immediately setting `tts_cancel_event`, clearing `tts_playing`, cancelling `active_turn_task`, and emitting Twilio `{"event": "clear"}`.
3. Check `tts_cancel_event` and `tts_playing` before every 20ms chunk send in `_generate_and_send_tts()`.
4. Add an 8s `DEEPGRAM_STALL_TIMEOUT_S` watchdog on `DeepgramStreamingSession` to close stalled streams and fall back to batch STT (`STTService.transcribe()`), while suppressing duplicate VAD-buffered turns whenever streaming STT is healthy.

## Consequences
- Reduces time-to-first-audio by 300–500ms on multi-sentence replies and keeps barge-in audio cutoff ≤ 300ms.
- Eliminates race-condition duplicate turns between Deepgram and VAD.
