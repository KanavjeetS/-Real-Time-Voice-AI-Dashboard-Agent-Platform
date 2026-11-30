-- ─────────────────────────────────────────────────────────────────
--  Bilingual Voice Agent — PostgreSQL Schema Initialization
--  Synchronized with backend/app/models/call.py & alembic 0001
--  Runs automatically on fresh PostgreSQL container startup.
-- ─────────────────────────────────────────────────────────────────

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- ── Agents (multi-tenant profiles) ───────────────────────────────
CREATE TABLE IF NOT EXISTS agents (
    id                UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id         VARCHAR(64) NOT NULL DEFAULT 'default',
    name              VARCHAR(100) NOT NULL,
    description       TEXT,
    system_prompt     TEXT NOT NULL,
    voice_english     VARCHAR(50) NOT NULL DEFAULT 'af_sarah',
    voice_hindi       VARCHAR(50) NOT NULL DEFAULT 'af_sky',
    language_mode     VARCHAR(20) NOT NULL DEFAULT 'auto',
    phone_number      VARCHAR(20),
    escalation_number VARCHAR(20),
    api_key_hash      VARCHAR(128),
    greeting_en       TEXT,
    greeting_hi       TEXT,
    is_active         BOOLEAN NOT NULL DEFAULT true,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_agents_tenant_id ON agents(tenant_id);

-- ── Leads / CRM ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS leads (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    phone         VARCHAR(20) NOT NULL,
    name          VARCHAR(100),
    email         VARCHAR(200),
    loan_amount   NUMERIC(15,2),
    loan_type     VARCHAR(50),
    callback_time VARCHAR(120),
    status        VARCHAR(30) NOT NULL DEFAULT 'pending',
    notes         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_leads_phone ON leads(phone);
CREATE INDEX IF NOT EXISTS ix_leads_status ON leads(status);

-- ── Calls ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS calls (
    id                UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    call_sid          VARCHAR(50) UNIQUE,
    agent_id          UUID REFERENCES agents(id),
    lead_id           VARCHAR(36),
    phone_number      VARCHAR(20) NOT NULL,
    direction         VARCHAR(10) NOT NULL DEFAULT 'outbound',
    status            VARCHAR(30) NOT NULL DEFAULT 'initiated',
    duration_seconds  INTEGER NOT NULL DEFAULT 0,
    detected_language VARCHAR(10) NOT NULL DEFAULT 'en',
    intent_label      VARCHAR(50),
    sentiment_score   NUMERIC(4,3),
    loan_amount       VARCHAR(64),
    callback_time     VARCHAR(120),
    transfer_status   VARCHAR(30),
    escalated_to      VARCHAR(30),
    summary           TEXT,
    summary_verified  BOOLEAN,
    recording_url     TEXT,
    slack_alert_sent  BOOLEAN NOT NULL DEFAULT false,
    started_at        TIMESTAMPTZ,
    ended_at          TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_calls_call_sid ON calls(call_sid);
CREATE INDEX IF NOT EXISTS ix_calls_lead_id ON calls(lead_id);
CREATE INDEX IF NOT EXISTS ix_calls_status ON calls(status);
CREATE INDEX IF NOT EXISTS idx_calls_created_at ON calls(created_at DESC);

-- ── Call Turns (per-utterance transcripts) ───────────────────────
CREATE TABLE IF NOT EXISTS call_turns (
    id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    call_id    UUID NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    turn_index INTEGER NOT NULL,
    speaker    VARCHAR(10) NOT NULL,
    transcript TEXT NOT NULL,
    language   VARCHAR(10),
    intent     VARCHAR(50),
    sentiment  NUMERIC(4,3),
    latency_ms INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_call_turns_call_id ON call_turns(call_id);

-- ── Do-Not-Call (DNC) Opt-Out Registry ───────────────────────────
CREATE TABLE IF NOT EXISTS dnc_entries (
    id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    phone      VARCHAR(20) NOT NULL UNIQUE,
    reason     VARCHAR(200),
    source     VARCHAR(30) NOT NULL DEFAULT 'manual',
    created_by VARCHAR(64),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_dnc_entries_phone ON dnc_entries(phone);

-- ── Callback Bookings ────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS callback_bookings (
    id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    call_sid   VARCHAR(50),
    lead_id    VARCHAR(36),
    phone      VARCHAR(20) NOT NULL,
    slot_iso   VARCHAR(120) NOT NULL,
    notes      TEXT,
    status     VARCHAR(30) NOT NULL DEFAULT 'scheduled',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_callback_bookings_call_sid ON callback_bookings(call_sid);
CREATE INDEX IF NOT EXISTS ix_callback_bookings_lead_id ON callback_bookings(lead_id);
CREATE INDEX IF NOT EXISTS ix_callback_bookings_phone ON callback_bookings(phone);
CREATE INDEX IF NOT EXISTS ix_callback_bookings_status ON callback_bookings(status);

-- ── Knowledge Base (pgvector RAG embeddings) ─────────────────────
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    content    TEXT NOT NULL,
    embedding  vector(768),
    source     VARCHAR(200),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_kb_embedding
    ON knowledge_chunks USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);

-- ── Alembic version stamp matching 0001_initial_schema ───────────
CREATE TABLE IF NOT EXISTS alembic_version (
    version_num VARCHAR(32) NOT NULL PRIMARY KEY
);

INSERT INTO alembic_version (version_num)
SELECT '0001_initial_schema'
WHERE NOT EXISTS (SELECT 1 FROM alembic_version);

-- ── Seed default agent ───────────────────────────────────────────
INSERT INTO agents (
    id,
    tenant_id,
    name,
    description,
    system_prompt,
    voice_english,
    voice_hindi,
    language_mode,
    greeting_en,
    greeting_hi
)
VALUES (
    '00000000-0000-0000-0000-000000000001',
    'default',
    'AI Calling Agent',
    'AI agent for loan follow-up and customer support calls',
    'You are Priya, an AI voice assistant for loan follow-up and support. Match customer language (English or Hindi), confirm loan amounts, handle objections with empathy, respect DNC opt-outs, and book callbacks.',
    'af_sarah',
    'af_sky',
    'auto',
    'Hi, this is Priya. This call may be recorded for quality purposes. How may I help you today?',
    'नमस्ते, मैं प्रिया बोल रही हूँ। गुणवत्ता के लिए यह कॉल रिकॉर्ड की जा सकती है। आज मैं आपकी क्या मदद कर सकती हूँ?'
) ON CONFLICT DO NOTHING;
