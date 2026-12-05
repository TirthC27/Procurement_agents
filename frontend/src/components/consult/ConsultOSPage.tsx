import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowUp, FileSearch, Loader2 } from 'lucide-react';
import apiService from '../../services/api';

type TenderOption = { tender_id: string; title: string; stage?: string };

const exampleQuestions = [
  'What is the earnest money deposit?',
  'What is the delivery or completion period?',
  'Which certifications must the bidder hold?',
  'What are the payment terms?',
];

/** Entry point for evidence-grounded tender consultation over the indexed tender documents. */
export default function ConsultOSPage() {
  const navigate = useNavigate();
  const [tenders, setTenders] = useState<TenderOption[]>([]);
  const [tenderId, setTenderId] = useState('');
  const [prompt, setPrompt] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    apiService.getAllTenders()
      .then((value: TenderOption[]) => {
        const list = Array.isArray(value) ? value : [];
        setTenders(list);
        if (list[0]) setTenderId(list[0].tender_id);
      })
      .catch((failure: Error) => setError(failure.message || 'Tenders are unavailable.'))
      .finally(() => setLoading(false));
  }, []);

  const selected = tenders.find(item => item.tender_id === tenderId);
  const start = () => {
    if (!selected) return;
    navigate(`/consult-os/${encodeURIComponent(selected.tender_id)}`, {
      state: { tenderName: selected.title, initialQuestion: prompt.trim() || undefined },
    });
  };

  return (
    <div className="min-h-screen w-full bg-gray-50 flex items-center justify-center px-4">
      <div className="w-full max-w-3xl">
        <div className="text-center mb-8">
          <h1 className="text-4xl md:text-5xl font-semibold text-gray-900 mb-3">Ask a tender</h1>
          <p className="text-sm text-gray-600 mb-10">
            Answers come only from the selected tender&apos;s indexed PDF, retrieved with Superlinked SIE (BGE-M3 and Qwen3
            reranking), explained by Groq, and returned with verified page citations.
          </p>
          <div className="relative bg-white rounded-2xl shadow-lg border border-gray-200 hover:shadow-xl transition-shadow text-left">
            <div className="px-5 pt-4">
              <label className="text-xs font-semibold uppercase tracking-wide text-gray-500">Tender</label>
              {loading ? <p className="py-2 text-sm text-gray-500">Loading tenders…</p> : (
                <select value={tenderId} onChange={event => setTenderId(event.target.value)}
                  className="mt-1 w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-900">
                  {tenders.map(item => <option key={item.tender_id} value={item.tender_id}>{item.tender_id} · {item.title}</option>)}
                </select>
              )}
            </div>
            <textarea
              value={prompt}
              onChange={event => setPrompt(event.target.value)}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); start(); }
              }}
              placeholder="Ask a question about this tender (optional)"
              rows={2}
              className="w-full px-5 py-4 text-base text-gray-900 placeholder-gray-400 bg-transparent border-none outline-none resize-none rounded-2xl"
            />
            <div className="flex items-center justify-between px-5 pb-3 pt-1">
              <span className="flex items-center gap-1.5 text-xs text-gray-500"><FileSearch className="w-4 h-4" /> Evidence-grounded answers or abstention</span>
              <button onClick={start} disabled={!selected}
                className="flex items-center justify-center w-9 h-9 rounded-lg bg-gray-900 text-white hover:bg-gray-800 transition-all disabled:opacity-30 disabled:cursor-not-allowed shadow-sm"
                aria-label="Open consultation">
                {loading ? <Loader2 className="w-5 h-5 animate-spin" /> : <ArrowUp className="w-5 h-5" />}
              </button>
            </div>
          </div>
          {error && <p role="alert" className="mt-4 text-sm text-red-700">{error}</p>}
          {!loading && !tenders.length && !error && <p className="mt-4 text-sm text-gray-600">Create a tender in Tender Manager and attach its PDF to start a consultation.</p>}
        </div>
        <div className="mt-8 space-y-2">
          <p className="text-xs text-gray-500 text-center mb-3">Example questions</p>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
            {exampleQuestions.map(question => (
              <button key={question} onClick={() => setPrompt(question)}
                className="text-left px-4 py-3 text-sm text-gray-700 bg-white border border-gray-200 rounded-lg hover:border-[#06AEA9] hover:shadow-sm transition-all">
                {question}
              </button>
            ))}
          </div>
        </div>
        <p className="mt-12 text-center text-xs text-gray-500">
          The consultant abstains when the indexed passages do not establish an answer. Verify cited pages before relying on them.
        </p>
      </div>
    </div>
  );
}
