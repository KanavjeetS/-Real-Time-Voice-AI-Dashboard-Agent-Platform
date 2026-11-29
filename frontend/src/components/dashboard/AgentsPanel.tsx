"use client";

import { useEffect, useState } from "react";
import { Edit3, Monitor, Plus, PowerOff, X } from "lucide-react";
import type { AgentCreate, AgentProfile, AgentUpdate, AuthUser } from "@/lib/types";
import { hasRole } from "@/lib/types";

interface AgentsPanelProps {
  agents: AgentProfile[];
  user: AuthUser | null;
  onSelectForCall: (agentId: string) => void;
  onCreateAgent: (payload: AgentCreate) => Promise<void>;
  onUpdateAgent: (agentId: string, payload: AgentUpdate) => Promise<void>;
  onDeactivateAgent: (agentId: string) => Promise<void>;
}

interface AgentFormState {
  tenant_id: string;
  name: string;
  description: string;
  system_prompt: string;
  voice_english: string;
  voice_hindi: string;
  language_mode: string;
  phone_number: string;
  escalation_number: string;
  greeting_en: string;
  greeting_hi: string;
}

const DEFAULT_FORM: AgentFormState = {
  tenant_id: "default",
  name: "",
  description: "",
  system_prompt:
    "You are Priya, a bilingual EN/HI loan follow-up specialist. Confirm loan amount and offer callback scheduling.",
  voice_english: "en-IN-NeerjaNeural",
  voice_hindi: "hi-IN-SwaraNeural",
  language_mode: "auto",
  phone_number: "",
  escalation_number: "",
  greeting_en: "",
  greeting_hi: "",
};

export function AgentsPanel({
  agents,
  user,
  onSelectForCall,
  onCreateAgent,
  onUpdateAgent,
  onDeactivateAgent,
}: AgentsPanelProps) {
  const isAdmin = hasRole(user, "admin");
  const [detailAgent, setDetailAgent] = useState<AgentProfile | null>(null);
  const [modalMode, setModalMode] = useState<"create" | "edit" | null>(null);
  const [editingAgentId, setEditingAgentId] = useState<string | null>(null);
  const [form, setForm] = useState<AgentFormState>(DEFAULT_FORM);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!detailAgent && !modalMode) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDetailAgent(null);
        setModalMode(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [detailAgent, modalMode]);

  const openCreateModal = () => {
    setForm(DEFAULT_FORM);
    setEditingAgentId(null);
    setError(null);
    setModalMode("create");
  };

  const openEditModal = (agent: AgentProfile) => {
    setForm({
      tenant_id: agent.tenant_id || "default",
      name: agent.name,
      description: agent.description || "",
      system_prompt: agent.system_prompt || DEFAULT_FORM.system_prompt,
      voice_english: agent.voice_english,
      voice_hindi: agent.voice_hindi,
      language_mode: agent.language_mode,
      phone_number: agent.phone_number || "",
      escalation_number: agent.escalation_number || "",
      greeting_en: agent.greeting_en || "",
      greeting_hi: agent.greeting_hi || "",
    });
    setEditingAgentId(agent.id);
    setError(null);
    setModalMode("edit");
  };

  const handleSave = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!form.name.trim() || !form.system_prompt.trim()) {
      setError("Agent name and system prompt are required.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      if (modalMode === "create") {
        await onCreateAgent({
          tenant_id: form.tenant_id.trim() || "default",
          name: form.name.trim(),
          description: form.description.trim() || null,
          system_prompt: form.system_prompt.trim(),
          voice_english: form.voice_english.trim() || "en-IN-NeerjaNeural",
          voice_hindi: form.voice_hindi.trim() || "hi-IN-SwaraNeural",
          language_mode: form.language_mode.trim() || "auto",
          phone_number: form.phone_number.trim() || null,
          escalation_number: form.escalation_number.trim() || null,
          greeting_en: form.greeting_en.trim() || null,
          greeting_hi: form.greeting_hi.trim() || null,
        });
      } else if (modalMode === "edit" && editingAgentId) {
        await onUpdateAgent(editingAgentId, {
          name: form.name.trim(),
          description: form.description.trim() || null,
          system_prompt: form.system_prompt.trim(),
          voice_english: form.voice_english.trim(),
          voice_hindi: form.voice_hindi.trim(),
          language_mode: form.language_mode.trim(),
          phone_number: form.phone_number.trim() || null,
          escalation_number: form.escalation_number.trim() || null,
          greeting_en: form.greeting_en.trim() || null,
          greeting_hi: form.greeting_hi.trim() || null,
        });
      }
      setModalMode(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save agent.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-white">Multi-Tenant Voice Agents</h2>
          <p className="text-sm text-zinc-300">
            Agent personalities, bilingual EN/HI voices, escalation targets, and tenant isolation.
          </p>
        </div>
        {isAdmin ? (
          <button type="button" onClick={openCreateModal} className="btn-primary text-xs">
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>Create Agent</span>
          </button>
        ) : (
          <span className="rounded-lg border border-white/10 bg-white/5 px-3 py-1.5 text-xs text-zinc-300">
            Admin role required to create or edit agents
          </span>
        )}
      </div>

      {agents.length === 0 ? (
        <div className="glass-panel py-16 text-center text-sm text-zinc-300">No agents found.</div>
      ) : (
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-3">
          {agents.map((agent) => (
            <article key={agent.id} className="glass-panel group space-y-5 p-6">
              <div className="flex items-start justify-between">
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-600 text-xl font-bold text-white shadow-lg shadow-indigo-500/20">
                  {agent.name.charAt(0)}
                </div>
                <span className="badge-pill bg-indigo-500/20 text-indigo-200">
                  tenant: {agent.tenant_id || "default"}
                </span>
              </div>

              <div>
                <h3 className="text-lg font-bold text-white">{agent.name}</h3>
                <p className="mt-1 text-xs font-semibold uppercase tracking-widest text-zinc-300">
                  Mode: {agent.language_mode}
                </p>
              </div>

              <div className="space-y-2.5 border-y border-white/10 py-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold uppercase tracking-wider text-zinc-300">
                    EN Voice
                  </span>
                  <span className="font-mono text-white">{agent.voice_english}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="font-semibold uppercase tracking-wider text-zinc-300">
                    HI Voice
                  </span>
                  <span className="font-mono text-white">{agent.voice_hindi}</span>
                </div>
                {agent.escalation_number && (
                  <div className="flex items-center justify-between">
                    <span className="font-semibold uppercase tracking-wider text-zinc-300">
                      Escalation
                    </span>
                    <span className="font-mono text-amber-200">{agent.escalation_number}</span>
                  </div>
                )}
              </div>

              {agent.description && <p className="text-xs text-zinc-300">{agent.description}</p>}

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => onSelectForCall(agent.id)}
                  className="grow cursor-pointer rounded-lg border border-white/15 bg-white/5 py-2 text-xs font-bold uppercase text-white transition-colors hover:bg-white/15"
                >
                  Use for call
                </button>
                <button
                  type="button"
                  onClick={() => setDetailAgent(agent)}
                  aria-label={`Inspect ${agent.name} details`}
                  className="cursor-pointer rounded-lg border border-white/15 bg-white/5 p-2 text-zinc-200 transition-colors hover:text-indigo-300"
                >
                  <Monitor className="h-4 w-4" aria-hidden="true" />
                </button>
                {isAdmin && (
                  <>
                    <button
                      type="button"
                      onClick={() => openEditModal(agent)}
                      aria-label={`Edit ${agent.name}`}
                      className="cursor-pointer rounded-lg border border-white/15 bg-white/5 p-2 text-zinc-200 transition-colors hover:text-indigo-300"
                    >
                      <Edit3 className="h-4 w-4" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      onClick={() => onDeactivateAgent(agent.id)}
                      aria-label={`Deactivate ${agent.name}`}
                      className="cursor-pointer rounded-lg border border-rose-400/30 bg-rose-500/10 p-2 text-rose-200 transition-colors hover:bg-rose-500/20"
                    >
                      <PowerOff className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </>
                )}
              </div>
            </article>
          ))}
        </div>
      )}

      {detailAgent && (
        <div
          className="fixed inset-0 z-[105] flex justify-end bg-black/70 backdrop-blur-sm"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget) setDetailAgent(null);
          }}
        >
          <aside
            role="dialog"
            aria-modal="true"
            aria-labelledby="agent-drawer-title"
            className="flex h-full w-full max-w-lg flex-col space-y-5 overflow-y-auto border-l border-white/15 bg-[#0e0f12] p-6"
          >
            <div className="flex items-start justify-between border-b border-white/10 pb-4">
              <div>
                <h3 id="agent-drawer-title" className="text-xl font-bold text-white">
                  {detailAgent.name}
                </h3>
                <p className="mt-1 font-mono text-xs text-zinc-300">
                  ID: {detailAgent.id} · Tenant: {detailAgent.tenant_id || "default"}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setDetailAgent(null)}
                aria-label="Close agent detail drawer"
                className="cursor-pointer rounded-lg p-1.5 text-zinc-300 hover:bg-white/10 hover:text-white"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>

            <dl className="grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <dt className="text-zinc-300">Language Mode</dt>
                <dd className="mt-1 font-semibold text-white">{detailAgent.language_mode}</dd>
              </div>
              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <dt className="text-zinc-300">Caller ID / Number</dt>
                <dd className="mt-1 font-mono text-white">{detailAgent.phone_number || "Default"}</dd>
              </div>
              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <dt className="text-zinc-300">English Voice</dt>
                <dd className="mt-1 font-mono text-white">{detailAgent.voice_english}</dd>
              </div>
              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <dt className="text-zinc-300">Hindi Voice</dt>
                <dd className="mt-1 font-mono text-white">{detailAgent.voice_hindi}</dd>
              </div>
              <div className="col-span-2 rounded-lg border border-white/10 bg-white/5 p-3">
                <dt className="text-zinc-300">Escalation Number</dt>
                <dd className="mt-1 font-mono text-white">
                  {detailAgent.escalation_number || "Not configured"}
                </dd>
              </div>
            </dl>

            {detailAgent.greeting_en && (
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                  English Greeting
                </p>
                <p className="rounded-lg border border-white/10 bg-white/5 p-3 text-xs text-zinc-100">
                  {detailAgent.greeting_en}
                </p>
              </div>
            )}

            {detailAgent.greeting_hi && (
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                  Hindi Greeting
                </p>
                <p className="rounded-lg border border-white/10 bg-white/5 p-3 text-xs text-zinc-100">
                  {detailAgent.greeting_hi}
                </p>
              </div>
            )}

            <div className="space-y-1">
              <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                System Prompt
              </p>
              <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded-lg border border-white/10 bg-black/50 p-3 font-mono text-xs text-zinc-200">
                {detailAgent.system_prompt || "Default system prompt"}
              </pre>
            </div>

            <div className="flex gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  onSelectForCall(detailAgent.id);
                  setDetailAgent(null);
                }}
                className="btn-primary grow py-2 text-xs"
              >
                Use for Call
              </button>
              {isAdmin && (
                <button
                  type="button"
                  onClick={() => {
                    const target = detailAgent;
                    setDetailAgent(null);
                    openEditModal(target);
                  }}
                  className="cursor-pointer rounded-lg border border-white/15 bg-white/5 px-4 py-2 text-xs font-semibold text-white hover:bg-white/10"
                >
                  Edit
                </button>
              )}
            </div>
          </aside>
        </div>
      )}

      {modalMode && (
        <div
          className="fixed inset-0 z-[110] flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget) setModalMode(null);
          }}
        >
          <form
            onSubmit={handleSave}
            role="dialog"
            aria-modal="true"
            aria-labelledby="agent-modal-title"
            className="glass-panel max-h-[90vh] w-full max-w-2xl space-y-4 overflow-y-auto bg-[#0e0f12]/95 p-6"
          >
            <div className="flex items-center justify-between border-b border-white/10 pb-3">
              <h3 id="agent-modal-title" className="text-lg font-bold text-white">
                {modalMode === "create" ? "Create Multi-Tenant Agent" : "Edit Agent Profile"}
              </h3>
              <button
                type="button"
                onClick={() => setModalMode(null)}
                aria-label="Close agent form"
                className="cursor-pointer rounded-lg p-1.5 text-zinc-300 hover:bg-white/10"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="agent-name" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Agent Name
                </label>
                <input
                  id="agent-name"
                  type="text"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  className="glass-input py-2 text-sm"
                  required
                />
              </div>
              <div>
                <label htmlFor="agent-tenant" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Tenant ID
                </label>
                <input
                  id="agent-tenant"
                  type="text"
                  value={form.tenant_id}
                  onChange={(e) => setForm({ ...form, tenant_id: e.target.value })}
                  disabled={modalMode === "edit"}
                  className="glass-input py-2 text-sm disabled:opacity-60"
                />
              </div>
              <div>
                <label htmlFor="agent-voice-en" className="mb-1 block text-xs font-semibold text-zinc-300">
                  English Voice
                </label>
                <input
                  id="agent-voice-en"
                  type="text"
                  value={form.voice_english}
                  onChange={(e) => setForm({ ...form, voice_english: e.target.value })}
                  className="glass-input py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="agent-voice-hi" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Hindi Voice
                </label>
                <input
                  id="agent-voice-hi"
                  type="text"
                  value={form.voice_hindi}
                  onChange={(e) => setForm({ ...form, voice_hindi: e.target.value })}
                  className="glass-input py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="agent-phone" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Outbound Caller ID
                </label>
                <input
                  id="agent-phone"
                  type="text"
                  value={form.phone_number}
                  onChange={(e) => setForm({ ...form, phone_number: e.target.value })}
                  placeholder="+15550100100"
                  className="glass-input py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="agent-escalation" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Escalation Number
                </label>
                <input
                  id="agent-escalation"
                  type="text"
                  value={form.escalation_number}
                  onChange={(e) => setForm({ ...form, escalation_number: e.target.value })}
                  placeholder="+919000000099"
                  className="glass-input py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="agent-lang-mode" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Language Mode
                </label>
                <select
                  id="agent-lang-mode"
                  value={form.language_mode}
                  onChange={(e) => setForm({ ...form, language_mode: e.target.value })}
                  className="glass-input py-2 text-sm"
                >
                  <option value="auto">auto (EN + HI)</option>
                  <option value="en">en</option>
                  <option value="hi">hi</option>
                </select>
              </div>
              <div>
                <label htmlFor="agent-desc" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Description
                </label>
                <input
                  id="agent-desc"
                  type="text"
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                  className="glass-input py-2 text-sm"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="agent-greeting-en" className="mb-1 block text-xs font-semibold text-zinc-300">
                  English Greeting
                </label>
                <input
                  id="agent-greeting-en"
                  type="text"
                  value={form.greeting_en}
                  onChange={(e) => setForm({ ...form, greeting_en: e.target.value })}
                  className="glass-input py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="agent-greeting-hi" className="mb-1 block text-xs font-semibold text-zinc-300">
                  Hindi Greeting
                </label>
                <input
                  id="agent-greeting-hi"
                  type="text"
                  value={form.greeting_hi}
                  onChange={(e) => setForm({ ...form, greeting_hi: e.target.value })}
                  className="glass-input py-2 text-sm"
                />
              </div>
            </div>

            <div>
              <label htmlFor="agent-prompt" className="mb-1 block text-xs font-semibold text-zinc-300">
                System Prompt
              </label>
              <textarea
                id="agent-prompt"
                rows={4}
                value={form.system_prompt}
                onChange={(e) => setForm({ ...form, system_prompt: e.target.value })}
                className="glass-input py-2 text-xs"
                required
              />
            </div>

            {error && (
              <p role="alert" className="text-xs font-medium text-rose-300">
                {error}
              </p>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setModalMode(null)}
                className="cursor-pointer rounded-lg border border-white/15 bg-white/5 px-4 py-2 text-xs font-semibold text-zinc-200 hover:bg-white/10"
              >
                Cancel
              </button>
              <button type="submit" disabled={saving} className="btn-primary px-4 py-2 text-xs">
                {saving ? "Saving…" : modalMode === "create" ? "Create Agent" : "Save Changes"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
