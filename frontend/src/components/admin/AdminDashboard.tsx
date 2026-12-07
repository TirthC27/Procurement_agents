import { useCallback, useEffect, useState } from 'react';
import { Activity, AlertCircle, Cpu, Database, Globe, PauseCircle, PlayCircle, Server, User } from 'lucide-react';
import apiService from '../../services/api';
import { useAuth } from '../../contexts/AuthContext';
import { formatDate } from '../../services/http';
import {
  Badge, Button, Card, CardHeader, DASH, Disclosure, EmptyState, ErrorState, KeyValue, LoadingState, Notice, Page, PageHeader,
  StatusBadge, TableFrame,
} from '../ui';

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

const recordLabels: Record<string, string> = {
  tenders: 'Tenders', awarded_tenders: 'Awarded tenders', submissions: 'Submissions', runs: 'Evaluation runs',
  active_runs: 'Active runs', purchase_orders: 'Purchase orders', benchmarks: 'Benchmarks', indexed_tender_documents: 'Indexed tender documents',
};
const label = (key: string) => recordLabels[key] || key.replace(/_/g, ' ').replace(/^\w/, c => c.toUpperCase());
const value = (n?: number | null) => (n == null ? DASH : n.toLocaleString('en-IN'));

/** Administration over the live deployment: provider configuration, spending controls and system health. */
export const AdminDashboard = () => {
  const { user } = useAuth();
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

  const providerRows = status ? [
    { name: 'Superlinked SIE', purpose: 'OCR, quote extraction, embeddings, reranking, guard, Whisper', on: status.providers.superlinked_sie },
    { name: 'Groq', purpose: 'Policy explanations and tender reasoning with verified excerpts', on: status.providers.groq },
    { name: 'Vapi', purpose: 'Browser negotiation calls (optional, paid)', on: status.providers.vapi },
  ] : [];
  const failedRuns = status ? status.recent.filter(run => run.state === 'failed' || run.state === 'interrupted') : [];
  const paused = status?.inference.paused;

  return (
    <Page>
      <PageHeader
        title="Administration"
        description="System health, model providers and inference spending controls for this deployment."
        actions={status && (
          <Button disabled={busy} loading={busy} variant={paused ? 'primary' : 'danger'} onClick={() => void togglePause()}
            icon={paused ? <PlayCircle className="h-4 w-4" /> : <PauseCircle className="h-4 w-4" />}>
            {paused ? 'Resume inference' : 'Pause inference'}
          </Button>
        )}
      />

      {error && status && <Notice tone="error" className="mb-4">{error}</Notice>}

      {!status && !error && <Card><LoadingState label="Loading system status…" /></Card>}
      {!status && error && <Card><ErrorState title="System status unavailable" message={error} /></Card>}

      {status && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-3">
            <div className="space-y-4 lg:col-span-2">
            {/* Inference */}
            <Card strong className="p-5">
              <CardHeader
                icon={<Activity className="h-[18px] w-[18px]" />}
                title="Hosted inference"
                description={paused
                  ? `Paused by ${status.inference.paused_by || 'an administrator'} · ${formatDate(status.inference.paused_at)}. New SIE, Groq and Vapi work is refused.`
                  : 'Running. Every inference request counts against the limits below.'}
                actions={paused ? <Badge tone="yellow">Paused</Badge> : <Badge tone="green">Running</Badge>}
              />
              <dl className="mt-5 grid grid-cols-2 gap-4 border-t border-hairline pt-4 sm:grid-cols-4">
                <KeyValue label="Requests last hour" value={value(status.inference.last_hour)} />
                <KeyValue label="Requests last 24 h" value={`${value(status.inference.last_day)} / ${value(status.inference.daily_total)}`} />
                <KeyValue label="Per-client hourly limit" value={value(status.inference.hourly_per_client)} />
                <KeyValue label="Access token required" value={status.inference.token_required ? 'Yes' : 'No'} />
              </dl>
            </Card>

            {/* Records */}
            <Card className="p-5">
              <CardHeader icon={<Database className="h-[18px] w-[18px]" />} title="Records" description="Document counts in MongoDB." />
              <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-4 sm:grid-cols-4">
                {Object.entries(status.records).map(([key, count]) => <KeyValue key={key} label={label(key)} value={value(count)} />)}
              </dl>
            </Card>
            </div>

            {/* Providers */}
            <Card className="p-5">
              <CardHeader icon={<Server className="h-[18px] w-[18px]" />} title="Model providers" description="API key presence only; keys are never shown." />
              <ul className="mt-3 divide-y divide-hairline">
                {providerRows.map(row => (
                  <li key={row.name} className="flex items-start justify-between gap-3 py-3">
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-ink">{row.name}</p>
                      <p className="text-xs text-muted">{row.purpose}</p>
                    </div>
                    {!row.on ? <Badge tone="yellow" title="API key is not set in the backend environment">Key missing</Badge>
                      : paused ? <Badge tone="neutral" title="Key configured; inference is paused">Paused</Badge>
                      : <Badge tone="green" title="Key configured">Available</Badge>}
                  </li>
                ))}
              </ul>
            </Card>
          </div>

          {/* Recent errors */}
          <Card className="p-5">
            <CardHeader icon={<AlertCircle className="h-[18px] w-[18px]" />} title="Recent errors"
              description={`Failed or interrupted runs among the ${status.recent.length} most recent workflow runs.`} />
            {failedRuns.length === 0
              ? <EmptyState className="py-6" title="No failed runs" description="None of the most recent workflow runs failed." />
              : <TableFrame className="mt-3">
                <table className="bt-table w-full">
                  <thead><tr><th>Run</th><th>Scenario</th><th>State</th><th>Started</th></tr></thead>
                  <tbody>{failedRuns.map(run => <tr key={run.run_id}>
                    <td className="font-mono text-xs">{run.run_id}</td><td>{run.scenario || DASH}</td>
                    <td><StatusBadge status={run.state} /></td><td className="text-muted">{formatDate(run.at)}</td>
                  </tr>)}</tbody>
                </table>
              </TableFrame>}
          </Card>

          {/* Diagnostics */}
          <div className="space-y-2">
            <Disclosure title="Configured models" icon={<Cpu className="h-4 w-4" />} summary={`${Object.keys(status.models).length} settings`}>
              <TableFrame>
                <table className="bt-table w-full">
                  <thead><tr><th>Setting</th><th>Model</th></tr></thead>
                  <tbody>{Object.entries(status.models).map(([key, model]) => <tr key={key}>
                    <td className="text-muted">{key}</td>
                    <td className="font-mono text-xs">{model || `${defaults[key] || DASH} (default)`}</td>
                  </tr>)}</tbody>
                </table>
              </TableFrame>
            </Disclosure>

            <Disclosure title="Recent workflow runs" icon={<Activity className="h-4 w-4" />} summary={`${status.recent.length} runs`}>
              {status.recent.length === 0 ? <p className="text-sm text-muted">No workflow runs recorded.</p> : (
                <TableFrame>
                  <table className="bt-table w-full">
                    <thead><tr><th>Run</th><th>Scenario</th><th>State</th><th>Decision</th><th>Started</th></tr></thead>
                    <tbody>{status.recent.map(run => <tr key={run.run_id}>
                      <td className="font-mono text-xs">{run.run_id}</td><td>{run.scenario || DASH}</td>
                      <td><StatusBadge status={run.state} /></td>
                      <td>{run.decision ? <StatusBadge status={run.decision} /> : DASH}</td>
                      <td className="text-muted">{formatDate(run.at)}</td>
                    </tr>)}</tbody>
                  </table>
                </TableFrame>
              )}
            </Disclosure>

            <Disclosure title="Allowed browser origins" icon={<Globe className="h-4 w-4" />} summary="APP_ORIGINS">
              {status.allowed_origins.length === 0 ? <p className="text-sm text-muted">{DASH}</p> : (
                <ul className="space-y-1 font-mono text-xs text-ink">{status.allowed_origins.map(origin => <li key={origin}>{origin}</li>)}</ul>
              )}
            </Disclosure>

            <Disclosure title="Signed-in demo account" icon={<User className="h-4 w-4" />}>
              <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <KeyValue label="Name" value={user?.fullName || DASH} />
                <KeyValue label="Email" value={user?.email || DASH} />
                <KeyValue label="Role" value={<span className="capitalize">{user?.role || DASH}</span>} />
                <KeyValue label="Employee ID" value={user?.employeeId || DASH} />
              </dl>
              <p className="mt-4 text-[13px] text-muted">This sandbox has one built-in demo account. The reviewer name entered at approval is recorded on each
                simulated purchase order and stage change; it is not an enterprise identity or authorization system.</p>
            </Disclosure>
          </div>
        </div>
      )}
    </Page>
  );
};
