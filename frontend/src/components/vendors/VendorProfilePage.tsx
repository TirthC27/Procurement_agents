import { ReactNode, useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, Edit, XCircle } from 'lucide-react';
import apiService from '../../services/api';
import { useAuth } from '../../contexts/AuthContext';
import { formatDate, formatPaise } from '../../services/http';
import {
  Badge, Button, Card, CardHeader, DASH, EmptyState, ErrorState, Field, KeyValue, LoadingState, Modal, Notice, Page,
  PageHeader, StatusBadge, TableFrame, Tabs, Textarea, Tone,
} from '../ui';

type Check = { check: string; passed: boolean };
type Quote = { quotation_id: string; run_id: string; scenario: string; reference: string | null; status: string; gross_paise: number | null; tender_id: string | null; at: string };
type Negotiation = { negotiation_id: string; mode: string; tender_id: string; linked_tender: string | null; state: string; decision: string | null;
  opening_inr: number | null; negotiated_inr: number | null; savings_paise: number | null; at: string };
type AwardRow = { receipt_id: string; run_id: string; total_paise: number; tender_id: string | null; award_id: string | null; final_tender_award: boolean; at: string };
type Participation = { submission_id: string; tender_id: string; tender_title: string | null; stage: number; evaluation_state: string | null;
  evaluation_score: number | null; status: string | null; won: boolean; pricing_finalized: boolean; at: string };
type History = { id: string; tender_id: string; sku: string; product: string; quantity: number; net_unit_paise: number;
  median_net_unit_paise: number; quoted_on: string; on_time: boolean };
type Note = { note: string; reviewer: string; at: string };
type Profile = {
  id: string; name: string; language: string; status: string; gst_band: string; on_time_pct: number;
  gst_verified: boolean; company_registered: boolean; compliance: Check[]; policy_id: string;
  performance: { register_on_time_pct: number; history_on_time_pct: number | null; historical_quotes: number; history_sample_size?: number;
    quotes_evaluated: number; eligible_quotes: number; held_quotes: number; awards: number };
  history: History[]; quotes: Quote[]; negotiations: Negotiation[]; awards: AwardRow[]; participation: Participation[]; notes: Note[];
};
type Tab = 'overview' | 'compliance' | 'quotations' | 'negotiations' | 'tenders' | 'history' | 'notes';

const label = (value: string | null | undefined) => (value || DASH).replace(/[_-]/g, ' ');
const languageNames: Record<string, string> = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish' };
const supplierTone: Record<string, Tone> = { Verified: 'green', 'Delivery risk': 'yellow', 'Compliance hold': 'red' };
/** Quotation statuses use the shared badge vocabulary; the backend calls a provider outage `awaiting_provider`. */
const quoteStatus = (status?: string | null) => status === 'awaiting_provider' ? 'provider_pending' : status;
const time = (value?: string | null) => { const parsed = value ? new Date(value).getTime() : NaN; return Number.isNaN(parsed) ? 0 : parsed; };

/** Groups rows by tender in first-seen order; rows inside a group are sorted oldest first so their position is the revision number. */
function groupByTender<T extends { at: string }>(rows: T[], key: (row: T) => string | null) {
  const groups = new Map<string, T[]>();
  rows.forEach(row => { const id = key(row) || ''; groups.set(id, [...(groups.get(id) || []), row]); });
  return [...groups.entries()].map(([tender, items]) => ({ tender, items: [...items].sort((a, b) => time(a.at) - time(b.at)) }))
    .sort((a, b) => time(b.items[b.items.length - 1].at) - time(a.items[a.items.length - 1].at));
}

function Section({ title, description, actions, children }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <Card strong className="overflow-hidden">
      <CardHeader title={title} description={description} actions={actions} className="p-5" />
      {children}
    </Card>
  );
}

export default function VendorProfilePage() {
  const { vendorId } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const [profile, setProfile] = useState<Profile>();
  const [error, setError] = useState('');
  const [activeTab, setActiveTab] = useState<Tab>('overview');
  const [showNotesModal, setShowNotesModal] = useState(false);
  const [newNote, setNewNote] = useState('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => {
    if (!vendorId) return;
    apiService.getVendor(vendorId).then(setProfile).catch((failure: Error) => setError(failure.message));
  }, [vendorId]);
  useEffect(load, [load]);

  async function saveNote() {
    if (!vendorId || !newNote.trim()) return;
    setSaving(true);
    setError('');
    try {
      await apiService.addVendorNote(vendorId, newNote, user?.fullName || 'Demo reviewer');
      setNewNote('');
      setShowNotesModal(false);
      load();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The note could not be saved.');
    } finally { setSaving(false); }
  }

  if (!profile) {
    return (
      <Page>
        <Card strong>
          {error
            ? <ErrorState title="Supplier profile unavailable" message={error}
              action={<Button onClick={() => navigate('/vendors')} icon={<ArrowLeft className="h-4 w-4" />}>Back to suppliers</Button>} />
            : <LoadingState label="Loading supplier profile…" />}
        </Card>
      </Page>
    );
  }

  const perf = profile.performance;
  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: 'overview', label: 'Overview' },
    { id: 'compliance', label: 'Compliance' },
    { id: 'quotations', label: 'Quotation history', count: profile.quotes.length },
    { id: 'negotiations', label: 'Negotiation history', count: profile.negotiations.length },
    { id: 'tenders', label: 'Tenders & awards', count: profile.participation.length + profile.awards.length },
    { id: 'history', label: 'Price history', count: profile.history.length },
    { id: 'notes', label: 'Notes', count: profile.notes.length },
  ];
  const finalAwards = profile.awards.filter(row => row.final_tender_award);
  const latestAward = finalAwards[0];
  const quoteGroups = groupByTender(profile.quotes, row => row.tender_id);
  const participationGroups = groupByTender(profile.participation, row => row.tender_id);
  const empty = (title: string, description?: string) => <EmptyState title={title} description={description} className="border-t border-hairline" />;
  const addNoteButton = <Button icon={<Edit className="h-4 w-4" />} onClick={() => setShowNotesModal(true)}>Add note</Button>;

  return (
    <Page>
      <PageHeader
        eyebrow={<Link to="/vendors" className="inline-flex items-center gap-1 hover:text-ink"><ArrowLeft className="h-3.5 w-3.5" /> Suppliers</Link>}
        title={profile.name}
        meta={<>
          <span>Supplier ID <span className="font-semibold text-ink">{profile.id}</span></span>
          <Badge tone={supplierTone[profile.status] || 'neutral'}>{profile.status}</Badge>
          <span>On-time delivery <span className="font-semibold text-ink bt-num">{perf.register_on_time_pct}%</span></span>
          <span>Synthetic record</span>
        </>}
        actions={addNoteButton}
      />

      <Tabs ariaLabel="Supplier profile sections" className="mb-6" value={activeTab} onChange={id => setActiveTab(id as Tab)}
        items={tabs.map(tab => ({
          id: tab.id, label: tab.label,
          badge: tab.count !== undefined ? <span className="rounded-full bg-subtle px-1.5 text-xs font-semibold text-muted bt-num">{tab.count}</span> : undefined,
        }))} />

      <div className="space-y-6">
        {error && <Notice tone="error">{error}</Notice>}

        {activeTab === 'overview' && <>
          <Card strong className="p-6">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-5 md:grid-cols-4">
              <KeyValue label="Registered supplier ID" value={profile.id} />
              <KeyValue label="Compliance status" value={profile.status} />
              <KeyValue label="Register on-time delivery" value={`${perf.register_on_time_pct}%`} />
              {/* Synthetic demo history, not measured supplier performance; the sample size is shown with the rate. */}
            <KeyValue label="On time in historical quotes" value={perf.history_on_time_pct != null
              ? `${perf.history_on_time_pct}% of ${perf.history_sample_size ?? perf.historical_quotes} synthetic records` : DASH} />
              <KeyValue label="Language" value={languageNames[profile.language] || profile.language || DASH} />
              <KeyValue label="GST band" value={profile.gst_band || DASH} />
              <KeyValue label="Quotations evaluated" value={`${perf.quotes_evaluated} (${perf.eligible_quotes} eligible, ${perf.held_quotes} held)`} />
              <KeyValue label="Simulated awards" value={perf.awards} />
            </dl>
          </Card>
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card className="p-5">
              <CardHeader title="Compliance checks" description={`Policy ${profile.policy_id}`}
                actions={<Button size="sm" variant="ghost" onClick={() => setActiveTab('compliance')}>View details</Button>} />
              <ul className="mt-4 space-y-2.5">
                {profile.compliance.map(item => <li key={item.check} className="flex items-center gap-2.5 text-sm">
                  {item.passed ? <CheckCircle2 className="h-4 w-4 text-[#3E9B4B]" /> : <XCircle className="h-4 w-4 text-danger" />}
                  <span className="text-ink">{item.check}</span>
                </li>)}
              </ul>
            </Card>
            <Card className="p-5">
              <CardHeader title="Latest tender award"
                actions={<Button size="sm" variant="ghost" onClick={() => setActiveTab('tenders')}>View all awards</Button>} />
              {latestAward ? <dl className="mt-4 grid grid-cols-2 gap-4">
                <KeyValue label="Tender" value={latestAward.tender_id || DASH} />
                <KeyValue label="Award" value={latestAward.award_id || DASH} />
                <KeyValue label="Purchase order" value={latestAward.receipt_id} />
                <KeyValue label="Approved amount" value={formatPaise(latestAward.total_paise)} />
              </dl> : <p className="mt-4 text-[13px] text-muted">No final tender award is recorded for this supplier.</p>}
            </Card>
          </div>
        </>}

        {activeTab === 'compliance' && <Section title="Compliance" description={`Checks applied by quotation policy ${profile.policy_id}`}>
          <ul className="border-t border-hairline">
            {profile.compliance.map(item => <li key={item.check} className="flex items-center justify-between gap-4 border-b border-hairline px-5 py-3.5 last:border-b-0">
              <span className="flex items-center gap-2.5 text-sm text-ink">
                {item.passed ? <CheckCircle2 className="h-4 w-4 text-[#3E9B4B]" /> : <XCircle className="h-4 w-4 text-danger" />}
                {item.check}
              </span>
              <Badge tone={item.passed ? 'green' : 'red'}>{item.passed ? 'Passed' : 'Failed'}</Badge>
            </li>)}
          </ul>
          <p className="border-t border-hairline px-5 py-3 text-xs text-muted">Checks come from the mock GST and company register that the quotation policy engine applies.</p>
        </Section>}

        {activeTab === 'quotations' && <Section title="Quotation history"
          description="Evaluated quotations grouped by tender. Revisions are numbered in the order they were evaluated.">
          {quoteGroups.length ? <TableFrame className="border-t border-hairline">
            <table className="bt-table min-w-[880px]">
              <thead><tr><th>Tender</th><th>Revision</th><th>Quotation</th><th>Reference</th><th>Status</th><th className="text-right">Total</th><th>Evaluated</th><th /></tr></thead>
              <tbody>{quoteGroups.map(group => [...group.items].reverse().map((quote, index) => {
                const revision = group.items.length - index;
                return <tr key={quote.quotation_id}>
                  <td className="whitespace-nowrap font-semibold text-ink">{index === 0 ? (group.tender || DASH) : ''}</td>
                  <td className="whitespace-nowrap text-[13px]">
                    Revision {revision} of {group.items.length}
                    {index === 0 && group.items.length > 1 && <Badge tone="outline" dot={false} className="ml-2">Latest</Badge>}
                  </td>
                  <td className="text-xs text-muted"><span className="break-all">{quote.quotation_id}</span><br />{label(quote.scenario)}</td>
                  <td>{quote.reference || DASH}</td>
                  <td><StatusBadge status={quoteStatus(quote.status)} /></td>
                  <td className="bt-num text-right">{formatPaise(quote.gross_paise)}</td>
                  <td className="whitespace-nowrap text-[13px] text-muted">{formatDate(quote.at)}</td>
                  <td className="text-right"><Button size="sm" variant="ghost" onClick={() => navigate(`/hackathon-demo?run=${quote.run_id}`)}>Open</Button></td>
                </tr>;
              }))}</tbody>
            </table>
          </TableFrame> : empty('No quotations evaluated yet', 'No quotations from this supplier have been evaluated yet.')}
        </Section>}

        {activeTab === 'negotiations' && <Section title="Negotiation history" description="Voice notes and browser calls recorded for this supplier.">
          {profile.negotiations.length ? <TableFrame className="border-t border-hairline">
            <table className="bt-table min-w-[900px]">
              <thead><tr><th>Negotiation</th><th>Mode</th><th>Tender</th><th className="text-right">Opening / unit excl. GST</th><th className="text-right">Final / unit excl. GST</th>
                <th className="text-right">Savings before GST</th><th>Outcome</th><th>Date</th></tr></thead>
              <tbody>{profile.negotiations.map(row => <tr key={row.negotiation_id}>
                <td className="text-xs text-muted break-all">{row.negotiation_id}</td>
                <td className="capitalize">{label(row.mode)}</td>
                <td>{row.linked_tender || row.tender_id || DASH}</td>
                <td className="bt-num text-right">{row.opening_inr == null ? DASH : formatPaise(row.opening_inr * 100)}</td>
                <td className="bt-num text-right">{row.negotiated_inr == null ? DASH : formatPaise(row.negotiated_inr * 100)}</td>
                <td className="bt-num text-right">{formatPaise(row.savings_paise)}
                  {row.savings_paise != null && row.savings_paise < 0 && <span className="block text-xs text-danger">price increase</span>}</td>
                <td className="capitalize">{label(row.decision || row.state)}</td>
                <td className="whitespace-nowrap text-[13px] text-muted">{formatDate(row.at)}</td>
              </tr>)}</tbody>
            </table>
          </TableFrame> : empty('No negotiations recorded', 'No voice notes or browser calls are recorded for this supplier.')}
        </Section>}

        {activeTab === 'tenders' && <>
          <Section title="Simulated purchase orders and awards" description="Orders approved for this supplier. Final tender awards carry an award ID.">
            {profile.awards.length ? <TableFrame className="border-t border-hairline">
              <table className="bt-table min-w-[820px]">
                <thead><tr><th>Purchase order</th><th>Tender</th><th>Award</th><th>Type</th><th className="text-right">Approved amount</th><th>Approved</th></tr></thead>
                <tbody>{profile.awards.map(row => <tr key={row.receipt_id}>
                  <td className="whitespace-nowrap font-semibold text-ink">{row.receipt_id}</td>
                  <td className="whitespace-nowrap">{row.tender_id || DASH}</td>
                  <td className="whitespace-nowrap">{row.award_id || DASH}</td>
                  <td>{row.final_tender_award ? <StatusBadge status="awarded" label="Final tender award" /> : <Badge tone="outline">Quotation approval</Badge>}</td>
                  <td className="bt-num text-right">{formatPaise(row.total_paise)}</td>
                  <td className="whitespace-nowrap text-[13px] text-muted">{formatDate(row.at)}</td>
                </tr>)}</tbody>
              </table>
            </TableFrame> : empty('No simulated orders', 'No simulated orders have been approved for this supplier.')}
          </Section>

          <Section title="Tender participation" description="Submissions to Tender Manager tenders, grouped by tender.">
            {participationGroups.length ? <div className="border-t border-hairline">
              {participationGroups.map(group => {
                const first = group.items[0];
                const won = group.items.some(row => row.won);
                return <div key={group.tender} className="border-b border-hairline px-5 py-4 last:border-b-0">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="font-semibold text-ink">{group.tender || DASH} · {first.tender_title || DASH}</p>
                      <p className="text-xs text-muted">{group.items.length} submission{group.items.length === 1 ? '' : 's'}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      {won && <StatusBadge status="awarded" />}
                      <Button size="sm" variant="ghost" onClick={() => navigate(`/tender-manager/${group.tender}`)}>Open tender</Button>
                    </div>
                  </div>
                  <TableFrame className="mt-3 rounded-xl border border-hairline">
                    <table className="bt-table min-w-[720px]">
                      <thead><tr><th>Revision</th><th>Submission</th><th>Stage</th><th>Evaluation</th><th className="text-right">Score</th><th>Result</th><th>Submitted</th></tr></thead>
                      <tbody>{[...group.items].reverse().map((row, index) => <tr key={row.submission_id}>
                        <td className="whitespace-nowrap text-[13px]">Revision {group.items.length - index}</td>
                        <td className="text-xs text-muted break-all">{row.submission_id}</td>
                        <td className="bt-num">{row.stage}</td>
                        <td className="capitalize">{label(row.evaluation_state)}</td>
                        <td className="bt-num text-right">{row.evaluation_score ?? DASH}</td>
                        <td><div className="flex flex-wrap gap-1.5">
                          {row.status ? <StatusBadge status={row.status} /> : <span className="text-muted">{DASH}</span>}
                          {row.pricing_finalized && <Badge tone="outline" dot={false}>Pricing finalized</Badge>}
                          {row.won && <StatusBadge status="awarded" />}
                        </div></td>
                        <td className="whitespace-nowrap text-[13px] text-muted">{formatDate(row.at)}</td>
                      </tr>)}</tbody>
                    </table>
                  </TableFrame>
                </div>;
              })}
            </div> : empty('No tender submissions', 'This supplier has not submitted to a Tender Manager tender.')}
          </Section>
        </>}

        {activeTab === 'history' && <Section title="Price history" description="Synthetic historical quotes used as the price-review baseline.">
          {profile.history.length ? <TableFrame className="border-t border-hairline">
            <table className="bt-table min-w-[900px]">
              <thead><tr><th>Record</th><th>Demo RFQ</th><th>Product</th><th className="text-right">Quantity</th><th className="text-right">Net / unit</th>
                <th className="text-right">Catalogue median</th><th>Quoted on</th><th>On time</th></tr></thead>
              <tbody>{profile.history.map(row => <tr key={row.id}>
                <td className="text-xs text-muted">{row.id}</td>
                <td>{row.tender_id}</td>
                <td>{row.product} <span className="text-xs text-muted">({row.sku})</span></td>
                <td className="bt-num text-right">{row.quantity}</td>
                <td className="bt-num text-right">{formatPaise(row.net_unit_paise)}</td>
                <td className="bt-num text-right">{formatPaise(row.median_net_unit_paise)}</td>
                <td className="whitespace-nowrap">{row.quoted_on}</td>
                <td>{row.on_time ? 'Yes' : 'No'}</td>
              </tr>)}</tbody>
            </table>
          </TableFrame> : empty('No historical quotes', 'No historical quotes are recorded for this supplier.')}
        </Section>}

        {activeTab === 'notes' && <Section title="Reviewer notes" description="Internal observations recorded by reviewers." actions={addNoteButton}>
          {profile.notes.length ? <ul className="border-t border-hairline">
            {profile.notes.map((note, index) => <li key={index} className="border-b border-hairline px-5 py-3.5 last:border-b-0">
              <p className="whitespace-pre-wrap text-sm text-ink">{note.note}</p>
              <p className="mt-1 text-xs text-muted">{note.reviewer} · {formatDate(note.at)}</p>
            </li>)}
          </ul> : empty('No notes yet', 'No notes recorded for this supplier.')}
        </Section>}
      </div>

      <Modal open={showNotesModal} onClose={() => setShowNotesModal(false)} title="Add internal note"
        description={`Visible to reviewers on ${profile.name}'s profile.`}
        footer={<>
          <Button onClick={() => setShowNotesModal(false)}>Cancel</Button>
          <Button variant="primary" onClick={() => void saveNote()} loading={saving} disabled={!newNote.trim()}>{saving ? 'Saving…' : 'Save note'}</Button>
        </>}>
        <Field label="Note" htmlFor="vendor-note" hint={`${newNote.length} / 1000 characters`}>
          <Textarea id="vendor-note" value={newNote} maxLength={1000} onChange={e => setNewNote(e.target.value)} rows={4}
            placeholder="Observation about this supplier" />
        </Field>
      </Modal>
    </Page>
  );
}
