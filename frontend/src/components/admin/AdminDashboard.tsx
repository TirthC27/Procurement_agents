import { useCallback, useEffect, useState } from 'react';
import { Activity, CheckCircle, Database, KeyRound, PauseCircle, PlayCircle, Shield, Users, XCircle } from 'lucide-react';
import apiService from '../../services/api';
import { useAuth } from '../../contexts/AuthContext';
import { formatDate } from '../../services/http';

type Status = {
  providers: Record<'superlinked_sie' | 'groq' | 'vapi', boolean>;
  models: Record<string, string | null>;
  allowed_origins: string[];
  inference: { hourly_per_client: number; daily_total: number; token_required: boolean; last_hour: number; last_day: number;
    paused: boolean; paused_by?: string; paused_at?: string };
  records: Record<string, number>;
  recent: { run_id: string; scenario: string; state: string; decision: string | null; at: string }[];
};

const defaults: Record<string, string> = {
  SIE_OCR_MODEL: 'lightonai/LightOnOCR-3-4B', SIE_EXTRACT_MODEL: 'Qwen/Qwen3.8-27B-FP8', SIE_EMBED_MODEL: 'BAAI/bge-m3',
  SIE_RERANK_MODEL: 'Qwen/Qwen3-Reranker-0.6B', SIE_GUARD_MODEL: 'Qwen/Qwen3Guard-Gen-4B',
  SIE_WHISPER_MODEL: 'openai/whisper-large-v3-turbo', GROQ_MODEL: 'qwen/qwen3.8-27b', TENDER_GROQ_MODEL: '(GROQ_MODEL)',
};

/** Administration over the live deployment: demo account, provider configuration and spending controls. */
export const AdminDashboard = () => {
  const { user } = useAuth();
  const [activeTab, setActiveTab] = useState<'users' | 'integrations' | 'system'>('users');
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    apiService.getOperationsStatus().then(setStatus).catch((failure: Error) => setError(failure.message));
  }, []);
  useEffect(load, [load]);

  async function togglePause() {
    if (!status) return;
    setBusy(true);
    setError('');
    try {
      setStatus(await apiService.setInferencePaused(!status.inference.paused, user?.fullName || 'Demo admin'));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The setting could not be saved.');
    } finally { setBusy(false); }
  }

  const tabs = [
    { key: 'users', label: 'Account', icon: Users },
    { key: 'integrations', label: 'Integrations', icon: KeyRound },
    { key: 'system', label: 'System', icon: Shield },
  ] as const;
  const providerRows = status ? [
    { name: 'Superlinked SIE', purpose: 'OCR, quote extraction, embeddings, reranking, guard, Whisper', on: status.providers.superlinked_sie },
    { name: 'Groq', purpose: 'Policy explanations and tender reasoning with verified excerpts', on: status.providers.groq },
    { name: 'Vapi', purpose: 'Browser negotiation calls (optional, paid)', on: status.providers.vapi },
  ] : [];

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="bg-white border-b border-gray-200 px-8 py-6">
        <h1 className="text-2xl font-bold text-gray-900">Admin Dashboard</h1>
        <p className="text-sm text-gray-600 mt-1">Demo account, model providers and inference spending controls for this deployment</p>
      </div>
      <div className="bg-white border-b border-gray-200 px-8">
        <nav className="flex space-x-8">
          {tabs.map(tab => <button key={tab.key} onClick={() => setActiveTab(tab.key)}
            className={`flex items-center gap-2 py-4 px-1 border-b-2 text-sm font-medium ${activeTab === tab.key ? 'border-primary text-primary' : 'border-transparent text-gray-500 hover:text-gray-700'}`}>
            <tab.icon className="w-4 h-4" /> {tab.label}
          </button>)}
        </nav>
      </div>
      <div className="max-w-6xl mx-auto px-8 py-6 space-y-6">
        {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}

        {activeTab === 'users' && <section className="bg-white rounded-lg border border-gray-200 p-6">
          <h2 className="text-lg font-semibold text-gray-900 mb-4">Signed-in demo account</h2>
          <dl className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <div><dt className="text-gray-500">Name</dt><dd className="font-medium">{user?.fullName}</dd></div>
            <div><dt className="text-gray-500">Email</dt><dd className="font-medium">{user?.email}</dd></div>
            <div><dt className="text-gray-500">Role</dt><dd className="font-medium capitalize">{user?.role}</dd></div>
            <div><dt className="text-gray-500">Employee ID</dt><dd className="font-medium">{user?.employeeId}</dd></div>
          </dl>
          <p className="mt-4 text-sm text-gray-600">This sandbox has one built-in demo account. The reviewer name entered at approval is recorded on each
            simulated purchase order and stage change; it is not an enterprise identity or authorization system.</p>
        </section>}

        {activeTab === 'integrations' && <section className="space-y-4">
          {!status && <p className="text-sm text-gray-500">Loading provider status…</p>}
          {providerRows.map(row => <div key={row.name} className="bg-white rounded-lg border border-gray-200 p-5 flex items-center justify-between">
            <div><h3 className="text-lg font-semibold text-gray-900">{row.name}</h3><p className="text-sm text-gray-600">{row.purpose}</p></div>
            <span className={`flex items-center gap-1 text-sm font-medium ${row.on ? 'text-green-700' : 'text-red-700'}`}>
              {row.on ? <CheckCircle className="w-5 h-5" /> : <XCircle className="w-5 h-5" />}{row.on ? 'Key configured' : 'Key missing'}</span>
          </div>)}
          {status && <div className="bg-white rounded-lg border border-gray-200 p-5">
            <h3 className="font-semibold text-gray-900 mb-3">Configured models</h3>
            <table className="w-full text-sm"><tbody>{Object.entries(status.models).map(([key, value]) => <tr key={key} className="border-b border-gray-100">
              <td className="py-1.5 text-gray-600">{key}</td><td className="py-1.5 font-mono text-xs">{value || `${defaults[key]} (default)`}</td>
            </tr>)}</tbody></table>
            <p className="mt-3 text-xs text-gray-500">Allowed browser origins (APP_ORIGINS): {status.allowed_origins.join(', ')}</p>
          </div>}
        </section>}

        {activeTab === 'system' && status && <section className="space-y-4">
          <div className="bg-white rounded-lg border border-gray-200 p-5">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="font-semibold text-gray-900">Hosted inference</h3>
                <p className="text-sm text-gray-600">{status.inference.paused
                  ? `Paused by ${status.inference.paused_by || 'an administrator'} · ${formatDate(status.inference.paused_at)}. New SIE, Groq and Vapi work is refused.`
                  : 'Running. Every inference request counts against the limits below.'}</p>
              </div>
              <button disabled={busy} onClick={() => void togglePause()}
                className={`flex items-center gap-2 px-4 py-2 rounded-lg text-white text-sm font-medium disabled:opacity-50 ${status.inference.paused ? 'bg-green-600 hover:bg-green-700' : 'bg-red-600 hover:bg-red-700'}`}>
                {status.inference.paused ? <PlayCircle className="w-4 h-4" /> : <PauseCircle className="w-4 h-4" />}
                {status.inference.paused ? 'Resume inference' : 'Pause inference'}
              </button>
            </div>
            <div className="mt-4 grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
              <div><p className="text-gray-500">Requests last hour</p><p className="text-xl font-bold">{status.inference.last_hour}</p></div>
              <div><p className="text-gray-500">Requests last 24 h</p><p className="text-xl font-bold">{status.inference.last_day} / {status.inference.daily_total}</p></div>
              <div><p className="text-gray-500">Per-client hourly limit</p><p className="text-xl font-bold">{status.inference.hourly_per_client}</p></div>
              <div><p className="text-gray-500">Access token required</p><p className="text-xl font-bold">{status.inference.token_required ? 'Yes' : 'No'}</p></div>
            </div>
          </div>
          <div className="bg-white rounded-lg border border-gray-200 p-5">
            <h3 className="font-semibold text-gray-900 mb-3 flex items-center gap-2"><Database className="w-4 h-4" /> MongoDB records</h3>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">{Object.entries(status.records).map(([key, value]) =>
              <div key={key} className="rounded border border-gray-100 p-3"><p className="text-gray-500 capitalize">{key.replace(/_/g, ' ')}</p><p className="text-lg font-bold">{value}</p></div>)}</div>
          </div>
          <div className="bg-white rounded-lg border border-gray-200 p-5">
            <h3 className="font-semibold text-gray-900 mb-3 flex items-center gap-2"><Activity className="w-4 h-4" /> Recent workflow runs</h3>
            <table className="w-full text-sm"><tbody>{status.recent.map(run => <tr key={run.run_id} className="border-b border-gray-100">
              <td className="py-1.5 font-mono text-xs">{run.run_id}</td><td className="py-1.5">{run.scenario}</td>
              <td className="py-1.5">{run.state}</td><td className="py-1.5">{run.decision || '—'}</td><td className="py-1.5 text-gray-500">{formatDate(run.at)}</td>
            </tr>)}</tbody></table>
          </div>
        </section>}
      </div>
    </div>
  );
};
