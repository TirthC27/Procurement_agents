import { useState, useRef, useEffect } from 'react';
import { useParams, useNavigate, useLocation } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import { evidenceRequest, tenderApi, TenderDocument, TenderSource } from '../../services/tenderEvidence';
import { TraceView, Trace } from '../demo/HackathonDemo';
import { ArrowLeft, Brain, Send, Loader2 } from 'lucide-react';

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date;
  evidence?: TenderSource[];
}

type ReferenceResult = { total: number; scored: number; correct: number; groq_input_tokens: number; median_batch_ms: number | null };

export default function FullConsultationPage() {
  const { tenderId } = useParams<{ tenderId: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const chatEndRef = useRef<HTMLDivElement>(null);
  const [documents, setDocuments] = useState<TenderDocument[]>([]);
  const [attachments, setAttachments] = useState<{ file_name: string; url: string }[]>([]);
  const [selectedDoc, setSelectedDoc] = useState('');
  const [documentError, setDocumentError] = useState('');
  const [documentBusy, setDocumentBusy] = useState(false);
  const [publisherUrl, setPublisherUrl] = useState('');
  const [remoteTitle, setRemoteTitle] = useState('');
  const [loadError, setLoadError] = useState('');
  const [benchmark, setBenchmark] = useState<Record<string, ReferenceResult>>();
  const [documentTrace, setDocumentTrace] = useState<Trace[]>([]);
  const [requirements, setRequirements] = useState<Record<string, {value: string | null; mandatory: boolean | null; evidence: TenderSource[]}>>({});
  const [sectionFilter, setSectionFilter] = useState('');
  const [searchOnly, setSearchOnly] = useState(false);
  const [pdfPage, setPdfPage] = useState<number>();
  const [tables, setTables] = useState<Array<Array<Array<string | null>>>>();
  const endpoint = `/tenders/${encodeURIComponent(tenderId || '')}/intelligence`;
  const document = documents.find(item => item.document_id === selectedDoc) || documents[0];

  useEffect(() => setTables(undefined), [selectedDoc, pdfPage]);

  useEffect(() => {
    if (!tenderId) return;
    let cancelled = false;
    let timer = 0;
    async function poll() {
      try {
        const value = await evidenceRequest<{ documents: TenderDocument[]; attachments: typeof attachments; title?: string;
          publisher_url?: string; benchmark?: {profiles: Record<string, ReferenceResult>} }>(endpoint);
        if (cancelled) return;
        setAttachments(value.attachments);
        setDocuments(value.documents);
        setRemoteTitle(value.title || '');
        setLoadError('');
        setPublisherUrl(value.publisher_url?.startsWith('https://') ? value.publisher_url : '');
        setBenchmark(value.benchmark?.profiles);
      } catch (failure) {
        if (!cancelled) setLoadError(failure instanceof Error ? failure.message : 'The tender is unavailable.');
      }
      if (!cancelled) timer = window.setTimeout(poll, 3000);
    }
    void poll();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [endpoint, tenderId]);

  function showEvidence(evidence: TenderSource[]) {
    return evidence.map((source, index) => {
      const linked = documents.find(item => item.document_id === source.document_id);
      return <div key={`${source.document_id}-${source.page}-${index}`} className="mt-2 border-l-2 border-teal-500 pl-2 text-xs">
        {linked && <button type="button" className="font-semibold text-teal-800 underline" onClick={() => {
          setSelectedDoc(source.document_id);
          setPdfPage(source.page);
        }}>Page {source.page} · {source.section}</button>}
        <p className="whitespace-pre-wrap">{source.quote}</p>
      </div>;
    });
  }

  async function indexAttachment(filename: string, file?: File) {
    setDocumentBusy(true);
    setDocumentError('');
    try {
      let documentId: string | undefined;
      if (file) {
        const form = new FormData();
        form.set('file', file);
        const uploaded = await evidenceRequest<{ file_name: string; document_id?: string }>(
          `/tenders/${encodeURIComponent(tenderId || '')}/attachments`, form,
        );
        filename = uploaded.file_name;
        documentId = uploaded.document_id;
      }
      documentId ||= (await evidenceRequest<{ document_id: string }>(endpoint, { filename })).document_id;
      setSelectedDoc(documentId);
      setPdfPage(undefined);
      setRequirements({});
    } catch (error) {
      setDocumentError((error as Error).message);
    } finally {
      setDocumentBusy(false);
    }
  }

  async function readRequirements(group: string) {
    if (!document) return;
    setDocumentBusy(true);
    setDocumentError('');
    try {
      const result = await evidenceRequest<{ requirements: typeof requirements; trace: Trace[] }>(
        `${endpoint}/${document.document_id}/query`, { mode: 'requirements', group });
      setRequirements(result.requirements);
      setDocumentTrace(result.trace);
    } catch (error) {
      setDocumentError((error as Error).message);
    } finally {
      setDocumentBusy(false);
    }
  }
  
  const locationState = location.state as { tenderName?: string; initialQuestion?: string } | null;
  const tenderName = remoteTitle || locationState?.tenderName || tenderId || 'Tender consultation';
  const [pendingQuestion, setPendingQuestion] = useState(locationState?.initialQuestion);
  const [messages, setMessages] = useState<ChatMessage[]>([{
    id: '1', role: 'assistant', timestamp: new Date(),
    content: 'Ask about this tender. Answers use only passages retrieved from its indexed PDF and cite the source pages. '
      + 'If the passages do not establish an answer, the consultant abstains.',
  }]);

  const [userInput, setUserInput] = useState('');
  const [isTyping, setIsTyping] = useState(false);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // A question entered on the ConsultOS start page is asked once the tender PDF index is ready.
  useEffect(() => {
    if (pendingQuestion && document?.state === 'ready') {
      setPendingQuestion(undefined);
      void handleSendMessage(pendingQuestion);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingQuestion, document?.state]);

  const handleSendMessage = async (question?: string) => {
    const currentInput = (question ?? userInput).trim();
    if (!currentInput) return;

    const userMessage: ChatMessage = {
      id: Date.now().toString(),
      role: 'user',
      content: currentInput,
      timestamp: new Date()
    };

    setMessages(prev => [...prev, userMessage]);
    if (question === undefined) setUserInput('');
    setIsTyping(true);

    try {
      if (document?.state === 'ready') {
        const result = await evidenceRequest<{ answer?: string; evidence?: TenderSource[]; trace: Trace[];
          passages?: Array<{ document_id: string; page: number; section: string; content: string }> }>(
          `${endpoint}/${document.document_id}/query`,
          { question: currentInput, mode: searchOnly ? 'search' : 'answer', section: sectionFilter || undefined });
        setDocumentTrace(result.trace);
        setMessages(previous => [...previous, {
          id: `tender-answer-${Date.now()}`, role: 'assistant', timestamp: new Date(),
          content: searchOnly ? (result.passages?.length ? 'Matching clauses' : 'No clauses match the selected filter.')
            : (result.answer || 'The retrieved passages do not establish an answer.'),
          evidence: result.evidence || result.passages?.map(({ content, ...source }) => ({ ...source, quote: content })),
        }]);
        return;
      }
      throw new Error(document
        ? 'The tender PDF is still being indexed. Ask again when indexing completes.'
        : attachments.length ? 'Index the tender PDF on the left before asking questions.'
          : 'This tender has no PDF yet. Upload the tender document on the left to index it.');
    } catch (error: any) {
      const errorMessage: ChatMessage = {
        id: (Date.now() + 1).toString(),
        role: 'assistant',
        content: error.message || 'The consultation service is unavailable.',
        timestamp: new Date()
      };

      setMessages(prev => [...prev, errorMessage]);
    } finally {
      setIsTyping(false);
    }
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSendMessage();
    }
  };

  return (
    <div className="h-screen flex flex-col bg-gray-50">
      {/* Header - Fixed */}
      <div className="bg-gradient-to-r from-[#06AEA9] to-[#028090] text-white px-6 py-4 shadow-lg flex-shrink-0 sticky top-0 z-50">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-4">
            <button
              onClick={() => navigate('/consult-os')}
              className="p-2 hover:bg-white/10 rounded-lg transition-colors"
            >
              <ArrowLeft className="h-5 w-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold">{tenderName}</h1>
              <p className="text-xs text-white/80">{tenderId} · answers cite pages of this tender&apos;s indexed PDF</p>
            </div>
          </div>
          <div className="flex items-center gap-2 bg-white/10 px-4 py-2 rounded-lg">
            <Brain className="h-5 w-5" />
            <span className="font-semibold">{document?.state === 'ready' ? 'Tender index ready' : documents.length ? 'Indexing tender' : 'No index yet'}</span>
          </div>
        </div>
      </div>

      {/* Two-Panel Layout */}
      <div className="flex-1 flex overflow-hidden">
        {/* LEFT PANEL - Intelligence & Analysis */}
        <div className="w-[45%] bg-white border-r border-gray-200 overflow-y-auto">
          <div className="p-6">
            <div className="flex items-center gap-3 mb-6">
              <div className="p-2 bg-gradient-to-br from-[#06AEA9]/20 to-[#028090]/20 rounded-lg">
                <Brain className="h-6 w-6 text-[#06AEA9]" />
              </div>
              <div>
                <h2 className="text-xl font-bold text-gray-900">Tender Intelligence</h2>
                <p className="text-sm text-gray-600">Requirements extracted from the indexed PDF, each with a verified excerpt</p>
              </div>
            </div>

            <div className="mb-4 space-y-3 text-sm">
              <label className="block">Tender PDF
                <input className="block" type="file" accept="application/pdf,.pdf" disabled={documentBusy} onChange={event => {
                  const file = event.target.files?.[0];
                  if (file) void indexAttachment(file.name, file);
                  event.target.value = '';
                }} />
              </label>
              {attachments.filter(file => !documents.some(item => item.filename === file.file_name && item.state !== 'failed')).map(file =>
                <button key={file.file_name} type="button" className="block text-teal-800 underline" disabled={documentBusy}
                  onClick={() => void indexAttachment(file.file_name)}>Index {file.file_name}</button>)}
              {documents.length > 0 && <select aria-label="Indexed tender PDF" className="w-full rounded border p-2" value={document?.document_id} onChange={event => {
                setSelectedDoc(event.target.value);
                setRequirements({});
                setDocumentTrace([]);
                setPdfPage(undefined);
              }}>{documents.map(item => <option key={item.document_id} value={item.document_id}>{item.filename}</option>)}</select>}
              {document?.progress && <p role="status">{document.progress.stage} · {document.progress.done} / {document.progress.total}</p>}
              {document?.error && <p role="alert">{document.error}</p>}
              {documentError && <p role="alert">{documentError}</p>}
              {loadError && <p role="alert" className="text-red-700">{loadError}</p>}
              {document?.state === 'ready' && <>
                <p>{document.page_count} pages · {document.chunk_count} indexed passages</p>
                {publisherUrl && <a href={publisherUrl} target="_blank" rel="noreferrer" className="text-teal-800 underline">Publisher’s PDF</a>}
                {benchmark && <details className="rounded border p-2">
                  <summary className="cursor-pointer">Reference tender benchmark</summary>
                  {Object.entries(benchmark).map(([profile, result]) => <p className="mt-1 text-xs" key={profile}>
                    {profile} · {result.scored ? `${result.correct}/${result.scored} correct` : 'No answers scored'}
                    {result.scored < result.total && ` · ${result.total - result.scored} unscored`}
                    {' · '}{result.groq_input_tokens.toLocaleString()} input tokens
                  </p>)}
                </details>}
                {!!document.ocr_warnings?.length && <p>OCR incomplete on pages {document.ocr_warnings.join(', ')}</p>}
                <div className="flex flex-wrap gap-2">
                  {['overview', 'technical', 'eligibility', 'financial', 'delivery'].map(group => <button key={group} type="button"
                    className="rounded border px-2 py-1 capitalize disabled:opacity-50" disabled={documentBusy}
                    onClick={() => void readRequirements(group)}>{group}</button>)}
                </div>
                <label>Section filter <input className="rounded border px-2 py-1" value={sectionFilter} onChange={e => setSectionFilter(e.target.value)} /></label>
                <label className="block"><input type="checkbox" checked={searchOnly} onChange={e => setSearchOnly(e.target.checked)} /> Search clauses using the chat input</label>
                {Object.entries(requirements).map(([field, value]) => <section key={field} className="rounded border p-2">
                  <h3 className="font-medium capitalize">{field.replace(/_/g, ' ')}</h3>
                  <p>{value.value || 'Unknown'}</p>
                  {value.mandatory === true && <p className="text-xs">Mandatory according to the cited wording</p>}
                  {value.mandatory === false && <p className="text-xs">Optional or preferred according to the cited wording</p>}
                  {showEvidence(value.evidence)}
                </section>)}
                <button type="button" className="text-teal-800 underline" onClick={() => setPdfPage(1)}>Open PDF</button>
                {pdfPage && <iframe title="Tender source page" key={`${document.document_id}-${pdfPage}`}
                  className="h-[480px] w-full rounded border" src={`${tenderApi}${document.url}#page=${pdfPage}`} />}
                {pdfPage && <button type="button" className="block text-teal-800 underline" onClick={() => {
                  void evidenceRequest<{ tables: typeof tables }>(`${endpoint}/${document.document_id}/query`, { mode: 'tables', page: pdfPage })
                    .then(value => setTables(value.tables)).catch(error => setDocumentError(error.message));
                }}>Extract tables from page {pdfPage}</button>}
                {tables && (tables.length ? tables.map((table, index) => <div key={index} className="overflow-auto">
                  <table className="w-full text-xs"><tbody>{table.map((row, rowIndex) => <tr key={rowIndex}>
                    {row.map((cell, cellIndex) => <td key={cellIndex} className="border p-1">{cell}</td>)}
                  </tr>)}</tbody></table>
                </div>) : <p>No structured tables detected on this page.</p>)}
                <button type="button" className="block text-teal-800 underline" onClick={() => {
                  void evidenceRequest<{ trace: Trace[] }>(`${endpoint}/${document.document_id}/query`, { mode: 'trace' })
                    .then(value => setDocumentTrace(value.trace)).catch(error => setDocumentError(error.message));
                }}>Show indexing trace</button>
                {documentTrace.length > 0 && <TraceView trace={documentTrace} />}
              </>}
            </div>
            {!attachments.length && !documents.length && <div className="rounded-xl border border-dashed border-gray-300 p-6 text-sm text-gray-600">
              This tender has no PDF attachment. Upload the tender document above. BidTrust indexes every page
              (PDFium text, SIE LightOnOCR for scans, BGE-M3 embeddings) before answering questions.
            </div>}
          </div>
        </div>

        {/* RIGHT PANEL - AI Consultant Chatbot */}
        <div className="flex-1 flex flex-col bg-gray-50">
          {/* Chat Header */}
          <div className="bg-white border-b border-gray-200 px-6 py-4 flex-shrink-0">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-gradient-to-br from-[#06AEA9]/20 to-[#028090]/20 rounded-lg">
                <Brain className="h-5 w-5 text-[#06AEA9]" />
              </div>
              <div>
                <h3 className="font-semibold text-gray-900">AI Tender Consultant</h3>
                <p className="text-xs text-gray-600">Ask questions to get deeper insights</p>
              </div>
            </div>
          </div>

          {/* Chat Messages */}
          <div className="flex-1 overflow-y-auto px-6 py-4 space-y-4">
            {messages.map((message) => (
              <div
                key={message.id}
                className={`flex ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}
              >
                <div
                  className={`max-w-[80%] rounded-xl px-4 py-3 ${
                    message.role === 'user'
                      ? 'bg-gradient-to-r from-[#06AEA9] to-[#028090] text-white'
                      : 'bg-white border border-gray-200 text-gray-900'
                  }`}
                >
                  {message.role === 'assistant' ? (
                    <div className="prose prose-sm max-w-none">
                      <ReactMarkdown
                        components={{
                          p: ({ children }) => <p className="text-sm leading-relaxed mb-2">{children}</p>,
                          ul: ({ children }) => <ul className="text-sm list-disc list-inside mb-2 space-y-1">{children}</ul>,
                          ol: ({ children }) => <ol className="text-sm list-decimal list-inside mb-2 space-y-1">{children}</ol>,
                          li: ({ children }) => <li className="text-sm">{children}</li>,
                          strong: ({ children }) => <strong className="font-semibold text-[#06AEA9]">{children}</strong>,
                          h1: ({ children }) => <h1 className="text-lg font-bold mb-2">{children}</h1>,
                          h2: ({ children }) => <h2 className="text-base font-bold mb-2">{children}</h2>,
                          h3: ({ children }) => <h3 className="text-sm font-semibold mb-1">{children}</h3>,
                          code: ({ children }) => <code className="bg-gray-100 px-1 py-0.5 rounded text-xs">{children}</code>,
                        }}
                      >
                        {message.content}
                      </ReactMarkdown>
                      {message.evidence && showEvidence(message.evidence)}
                    </div>
                  ) : (
                    <p className="text-sm whitespace-pre-wrap">{message.content}</p>
                  )}
                  <span
                    className={`text-xs mt-2 block ${
                      message.role === 'user' ? 'text-white/70' : 'text-gray-500'
                    }`}
                  >
                    {message.timestamp.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                  </span>
                </div>
              </div>
            ))}
            {isTyping && (
              <div className="flex justify-start">
                <div className="bg-white border border-gray-200 rounded-xl px-4 py-3">
                  <div className="flex items-center gap-2">
                    <Loader2 className="h-4 w-4 animate-spin text-[#06AEA9]" />
                    <span className="text-sm text-gray-600">AI is thinking...</span>
                  </div>
                </div>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          {/* Chat Input */}
          <div className="bg-white border-t border-gray-200 px-6 py-4 flex-shrink-0">
            <div className="flex items-end gap-3">
              <div className="flex-1">
                <textarea
                  value={userInput}
                  onChange={(e) => setUserInput(e.target.value)}
                  onKeyPress={handleKeyPress}
                  placeholder="Ask about technical specs, costs, risks, vendors, or any tender details..."
                  rows={3}
                  className="w-full px-4 py-3 border-2 border-gray-300 rounded-xl focus:border-[#06AEA9] focus:outline-none resize-none"
                />
              </div>
              <button
                onClick={() => void handleSendMessage()}
                disabled={!userInput.trim() || isTyping}
                className="px-6 py-3 bg-gradient-to-r from-[#06AEA9] to-[#028090] text-white rounded-xl hover:from-[#028090] hover:to-[#025f6a] transition-all disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-2 h-[52px]"
              >
                <Send className="h-5 w-5" />
                <span className="font-semibold">Send</span>
              </button>
            </div>
            <p className="text-xs text-gray-500 mt-2">
              Press Enter to send, Shift+Enter for new line
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
