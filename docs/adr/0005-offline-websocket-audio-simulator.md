# ADR-0005: Offline Synthetic Audio WebSocket Call Simulator

**Status:** Accepted  
**Date:** 2026-11-29  

## Context
Live Twilio PSTN, Groq, and Deepgram calls require paid API credentials and cannot run in offline CI or `< 5 min` local demonstrations. Function-level Python mocks bypass WebSocket framing, μ-law audio decoding, VAD energy thresholds, 150ms barge-in debounce, and token authentication.

## Decision
1. Build `simulator/` (`python -m simulator.run`) as a real WebSocket client speaking the Twilio Media Streams JSON protocol (`connected`, `start`, `media`, `clear`, `stop`) against `WS /api/v1/ws/twilio?token=...`.
2. Encode scripted utterances into genuine 8 kHz G.711 μ-law multi-harmonic speech waveforms with embedded acoustic FSK framing (`simulator/audio_codec.py`), and pair them with deterministic offline STT/LLM/TTS/Twilio adapters (`providers_offline.py`).
3. Support active barge-in injection (sending caller speech frames mid-TTS playback) and measure `barge_in_stop_ms`, `stt_ms`, `llm_ms`, `tts_ms`, `playback_ms`, and scenario completion.

## Consequences
- Exercises the entire FastAPI + WebSocket + VAD + Orchestrator + TTS + CRM + OTel stack deterministically offline with zero paid keys.
- Live Groq/Deepgram/Twilio accuracy and PSTN latency remain clearly tagged as `BLOCKED_AWAITING_CREDENTIALS` until live keys are provided.
