import { useCallback, useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { ArrowLeft, Award, Building2, CheckCircle, Clock, FileText, MessageSquare, PhoneCall, Shield, XCircle, Edit } from 'lucide-react';
import apiService from '../../services/api';
import { useAuth } from '../../contexts/AuthContext';
import { formatDate, formatPaise } from '../../services/http';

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
  performance: { register_on_time_pct: number; history_on_time_pct: number | null; historical_quotes: number;
    quotes_evaluated: number; eligible_quotes: number; held_quotes: number; awards: number };
  history: History[]; quotes: Quote[]; negotiations: Negotiation[]; awards: AwardRow[]; participation: Participation[]; notes: Note[];
};
type Tab = 'overview' | 'quotations' | 'negotiations' | 'tenders' | 'history';

const label = (value: string | null | undefined) => (value || '—').replace(/[_-]/g, ' ');
const languageNames: Record<string, string> = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish' };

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
    return <div className="min-h-screen flex items-center justify-center bg-gray-50">
      {error ? <div className="text-center"><p role="alert" className="text-red-700">{error}</p>
        <button className="mt-3 text-[#06AEA9] underline" onClick={() => navigate('/vendors')}>Back to vendors</button></div>
        : <p className="text-gray-600">Loading supplier profile…</p>}
    </div>;
  }

  const statusColor = profile.status === 'Verified' ? 'bg-green-100 text-green-700 border-green-300'
    : profile.status === 'Delivery risk' ? 'bg-orange-100 text-orange-700 border-orange-300' : 'bg-red-100 text-red-700 border-red-300';
  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: 'overview', label: 'Overview' },
    { id: 'quotations', label: 'Quotations', count: profile.quotes.length },
    { id: 'negotiations', label: 'Negotiations', count: profile.negotiations.length },
    { id: 'tenders', label: 'Tenders & awards', count: profile.participation.length + profile.awards.length },
    { id: 'history', label: 'Price history', count: profile.history.length },
  ];
  const card = 'bg-white rounded-lg border border-gray-200 p-6';
  const empty = (text: string) => <p className="text-sm text-gray-500">{text}</p>;

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="bg-gradient-to-r from-[#06AEA9] to-[#028090] text-white px-8 py-6 shadow-sm">
        <div className="max-w-7xl mx-auto">
          <button onClick={() => navigate('/vendors')} className="flex items-center gap-2 text-white/90 hover:text-white mb-4 text-sm">
            <ArrowLeft className="w-4 h-4" /> Back to Vendors
          </button>
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-center gap-4">
              <div className="w-14 h-14 rounded-xl bg-white/20 flex items-center justify-center"><Building2 className="w-8 h-8" /></div>
              <div>
                <h1 className="text-2xl font-bold">{profile.name}</h1>
                <p className="text-white/80 text-sm">{profile.id} · {languageNames[profile.language] || profile.language} · GST band {profile.gst_band} · synthetic record</p>
              </div>
            </div>
            <div className="flex items-center gap-3">
              <span className={`px-3 py-1 rounded-full text-xs font-semibold border ${statusColor}`}>{profile.status}</span>
              <button onClick={() => setShowNotesModal(true)} className="flex items-center gap-2 px-4 py-2 bg-white text-[#06AEA9] rounded-lg text-sm font-medium hover:bg-gray-50">
                <Edit className="w-4 h-4" /> Add note
              </button>
            </div>
          </div>
        </div>
      </div>

      <div className="bg-white border-b border-gray-200 px-8">
        <div className="max-w-7xl mx-auto flex gap-6">
          {tabs.map(tab => <button key={tab.id} onClick={() => setActiveTab(tab.id)}
            className={`py-4 text-sm font-medium border-b-2 ${activeTab === tab.id ? 'border-[#06AEA9] text-[#06AEA9]' : 'border-transparent text-gray-600 hover:text-gray-900'}`}>
            {tab.label}{tab.count !== undefined && <span className="ml-1 text-xs text-gray-500">({tab.count})</span>}
          </button>)}
        </div>
      </div>

      <div className="max-w-7xl mx-auto px-8 py-6 space-y-6">
        {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}
        {activeTab === 'overview' && <>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
            {[
              { title: 'Register on-time delivery', value: `${profile.performance.register_on_time_pct}%`, icon: Clock },
              { title: 'Quotes evaluated', value: profile.performance.quotes_evaluated, icon: FileText },
              { title: 'Eligible / held quotes', value: `${profile.performance.eligible_quotes} / ${profile.performance.held_quotes}`, icon: Shield },
              { title: 'Simulated awards', value: profile.performance.awards, icon: Award },
            ].map(item => <div key={item.title} className="bg-white rounded-lg border border-gray-200 p-5">
              <div className="flex items-center justify-between mb-2"><p className="text-sm text-gray-600">{item.title}</p><item.icon className="w-5 h-5 text-[#06AEA9]" /></div>
              <p className="text-2xl font-bold text-gray-900">{item.value}</p>
            </div>)}
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <section className={card}>
              <h2 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-2"><Shield className="w-5 h-5 text-[#06AEA9]" /> Compliance (policy {profile.policy_id})</h2>
              <div className="space-y-3">{profile.compliance.map(item => <div key={item.check} className="flex items-center gap-3">
                {item.passed ? <CheckCircle className="w-5 h-5 text-green-600" /> : <XCircle className="w-5 h-5 text-red-600" />}
                <span className="text-sm text-gray-900">{item.check}</span>
              </div>)}</div>
              <p className="mt-4 text-xs text-gray-500">Checks come from the mock GST and company register that the quotation policy engine applies.</p>
            </section>
            <section className={card}>
              <h2 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-2"><MessageSquare className="w-5 h-5 text-[#06AEA9]" /> Reviewer notes</h2>
              {profile.notes.length ? <div className="space-y-3">{profile.notes.map((note, index) => <div key={index} className="border-l-2 border-[#06AEA9] pl-3">
                <p className="text-sm text-gray-900">{note.note}</p>
                <p className="text-xs text-gray-500">{note.reviewer} · {formatDate(note.at)}</p>
              </div>)}</div> : empty('No notes recorded for this supplier.')}
            </section>
          </div>
          <section className={card}>
            <h2 className="text-lg font-bold text-gray-900 mb-2">Historical performance</h2>
            <p className="text-sm text-gray-700">{profile.performance.historical_quotes} synthetic historical quotes
              {profile.performance.history_on_time_pct != null && ` · ${profile.performance.history_on_time_pct}% delivered on time in that history`}.</p>
          </section>
        </>}

        {activeTab === 'quotations' && <section className={card}>
          <h2 className="text-lg font-bold text-gray-900 mb-4">Evaluated quotations</h2>
          {profile.quotes.length ? <table className="w-full text-sm"><thead className="bg-gray-50"><tr>
            {['Quotation', 'Reference', 'Tender', 'Status', 'Total', 'Date', ''].map(title => <th key={title} className="p-2 text-left font-semibold text-gray-700">{title}</th>)}
          </tr></thead><tbody className="divide-y divide-gray-100">{profile.quotes.map(quote => <tr key={quote.quotation_id}>
            <td className="p-2 text-xs text-gray-600">{quote.quotation_id}<br />{label(quote.scenario)}</td>
            <td className="p-2">{quote.reference || '—'}</td><td className="p-2">{quote.tender_id || '—'}</td>
            <td className="p-2 capitalize">{label(quote.status)}</td><td className="p-2">{formatPaise(quote.gross_paise)}</td>
            <td className="p-2 text-gray-500">{formatDate(quote.at)}</td>
            <td className="p-2"><button className="text-[#06AEA9] underline" onClick={() => navigate(`/hackathon-demo?run=${quote.run_id}`)}>Open</button></td>
          </tr>)}</tbody></table> : empty('No quotations from this supplier have been evaluated yet.')}
        </section>}

        {activeTab === 'negotiations' && <section className={card}>
          <h2 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-2"><PhoneCall className="w-5 h-5 text-[#06AEA9]" /> Voice negotiations</h2>
          {profile.negotiations.length ? <table className="w-full text-sm"><thead className="bg-gray-50"><tr>
            {['Negotiation', 'Mode', 'Tender', 'Opening', 'Final', 'Savings before GST', 'Outcome', 'Date'].map(title => <th key={title} className="p-2 text-left font-semibold text-gray-700">{title}</th>)}
          </tr></thead><tbody className="divide-y divide-gray-100">{profile.negotiations.map(row => <tr key={row.negotiation_id}>
            <td className="p-2 text-xs text-gray-600">{row.negotiation_id}</td><td className="p-2 capitalize">{label(row.mode)}</td>
            <td className="p-2">{row.linked_tender || row.tender_id}</td>
            <td className="p-2">{row.opening_inr == null ? '—' : formatPaise(row.opening_inr * 100)}</td>
            <td className="p-2">{row.negotiated_inr == null ? '—' : formatPaise(row.negotiated_inr * 100)}</td>
            <td className="p-2">{formatPaise(row.savings_paise)}</td>
            <td className="p-2 capitalize">{label(row.decision || row.state)}</td><td className="p-2 text-gray-500">{formatDate(row.at)}</td>
          </tr>)}</tbody></table> : empty('No voice notes or browser calls are recorded for this supplier.')}
        </section>}

        {activeTab === 'tenders' && <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <section className={card}>
            <h2 className="text-lg font-bold text-gray-900 mb-4">Tender participation</h2>
            {profile.participation.length ? <div className="space-y-3">{profile.participation.map(row => <div key={row.submission_id} className="rounded-lg border border-gray-200 p-3 text-sm">
              <p className="font-medium text-gray-900">{row.tender_id} · {row.tender_title}</p>
              <p className="text-gray-600">Submission {row.submission_id} · stage {row.stage} · evaluation {label(row.evaluation_state)}
                {row.evaluation_score != null && ` · score ${row.evaluation_score}`}{row.status && ` · ${label(row.status)}`}
                {row.pricing_finalized && ' · pricing finalized'}{row.won && ' · awarded'}</p>
              <button className="mt-1 text-[#06AEA9] underline" onClick={() => navigate(`/tender-manager/${row.tender_id}`)}>Open tender</button>
            </div>)}</div> : empty('This supplier has not submitted to a Tender Manager tender.')}
          </section>
          <section className={card}>
            <h2 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-2"><Award className="w-5 h-5 text-[#06AEA9]" /> Simulated purchase orders and awards</h2>
            {profile.awards.length ? <div className="space-y-3">{profile.awards.map(row => <div key={row.receipt_id} className="rounded-lg border border-gray-200 p-3 text-sm">
              <p className="font-medium text-gray-900">{row.receipt_id} · {formatPaise(row.total_paise)}</p>
              <p className="text-gray-600">{row.final_tender_award ? `Final award ${row.award_id} · tender ${row.tender_id}` : 'Quotation approval (no tender award)'} · {formatDate(row.at)}</p>
            </div>)}</div> : empty('No simulated orders have been approved for this supplier.')}
          </section>
        </div>}

        {activeTab === 'history' && <section className={card}>
          <h2 className="text-lg font-bold text-gray-900 mb-4">Synthetic historical quotes (price-review baseline)</h2>
          {profile.history.length ? <table className="w-full text-sm"><thead className="bg-gray-50"><tr>
            {['Record', 'Demo RFQ', 'Product', 'Quantity', 'Net / unit', 'Catalogue median', 'Quoted on', 'On time'].map(title => <th key={title} className="p-2 text-left font-semibold text-gray-700">{title}</th>)}
          </tr></thead><tbody className="divide-y divide-gray-100">{profile.history.map(row => <tr key={row.id}>
            <td className="p-2 text-xs text-gray-600">{row.id}</td><td className="p-2">{row.tender_id}</td><td className="p-2">{row.product} ({row.sku})</td>
            <td className="p-2">{row.quantity}</td><td className="p-2">{formatPaise(row.net_unit_paise)}</td><td className="p-2">{formatPaise(row.median_net_unit_paise)}</td>
            <td className="p-2">{row.quoted_on}</td><td className="p-2">{row.on_time ? 'Yes' : 'No'}</td>
          </tr>)}</tbody></table> : empty('No historical quotes are recorded for this supplier.')}
        </section>}
      </div>

      {showNotesModal && <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4">
        <div className="bg-white rounded-lg shadow-xl max-w-lg w-full p-6">
          <h3 className="text-xl font-bold text-gray-900 mb-4">Add Internal Note</h3>
          <textarea value={newNote} maxLength={1000} onChange={e => setNewNote(e.target.value)} rows={4}
            className="w-full px-4 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-[#06AEA9]" placeholder="Observation about this supplier" />
          <div className="mt-4 flex justify-end gap-3">
            <button onClick={() => setShowNotesModal(false)} className="px-4 py-2 border border-gray-300 rounded-lg text-gray-700 hover:bg-gray-50">Cancel</button>
            <button onClick={() => void saveNote()} disabled={saving || !newNote.trim()} className="px-4 py-2 bg-[#06AEA9] text-white rounded-lg hover:bg-[#028090] disabled:opacity-50">
              {saving ? 'Saving…' : 'Save note'}
            </button>
          </div>
        </div>
      </div>}
    </div>
  );
}
