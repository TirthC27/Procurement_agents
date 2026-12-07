import { useState, useRef, useEffect, ReactNode } from 'react';
import { useParams, useNavigate, useLocation } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import { evidenceRequest, documentUrl, TenderDocument, TenderSource } from '../../services/tenderEvidence';
import { TraceView, Trace } from '../demo/HackathonDemo';
import { ArrowLeft, ExternalLink, FileText, Loader2, PanelLeft, Quote, Send, Sparkles, Upload, X } from 'lucide-react';
import { Badge, Button, cx, DASH, Disclosure, IconButton, Input, Notice, StatusBadge } from '../ui';

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date;
  evidence?: TenderSource[];
}

type ReferenceResult = { total: number; scored: number; correct: number; groq_input_tokens: number; median_batch_ms: number | null };

/** Questions offered before a conversation begins. Clicking one only fills the input; nothing is sent automatically. */
const suggestedQuestions = [
  'What is the earnest money deposit?',
  'What is the delivery or completion period?',
  'Which certifications must the bidder hold?',
  'What are the payment terms?',
];

const SECTION_GROUPS = ['overview', 'technical', 'eligibility', 'financial', 'delivery'];

/** Document index state as reported by the backend, in UI language. */
const documentBadge = (state?: TenderDocument['state']) => state === 'ready' ? <StatusBadge status="ready" label="Indexed" />
  : state === 'queued' ? <StatusBadge status="indexing" label="Indexing" />
    : state === 'failed' ? <StatusBadge status="failed" label="Indexing failed" /> : <span className="text-muted">{DASH}</span>;

function NavSection({ title, children, aside }: { title: ReactNode; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="border-b border-hairline px-4 py-4 last:border-b-0">
      <div className="mb-2.5 flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-muted">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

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
  const [matchedSubset, setMatchedSubset] = useState<{ questions: number; correct: Record<string, number> }>();
  const [documentTrace, setDocumentTrace] = useState<Trace[]>([]);
  const [requirements, setRequirements] = useState<Record<string, {value: string | null; mandatory: boolean | null; evidence: TenderSource[]}>>({});
  const [sectionFilter, setSectionFilter] = useState('');
  const [searchOnly, setSearchOnly] = useState(false);
  const [pdfPage, setPdfPage] = useState<number>();
  const [tables, setTables] = useState<Array<Array<Array<string | null>>>>();
  // Presentation-only state: drawers on small screens, the citation being viewed and the last section read.
  const [navOpen, setNavOpen] = useState(false);
  const [activeSource, setActiveSource] = useState<TenderSource>();
  const [activeGroup, setActiveGroup] = useState('');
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
          publisher_url?: string; benchmark?: {profiles: Record<string, ReferenceResult>; matched_subset?: { questions: number; correct: Record<string, number> }} }>(endpoint);
        if (cancelled) return;
        setAttachments(value.attachments);
        setDocuments(value.documents);
        setRemoteTitle(value.title || '');
        setLoadError('');
        setPublisherUrl(value.publisher_url?.startsWith('https://') ? value.publisher_url : '');
        setBenchmark(value.benchmark?.profiles);
      setMatchedSubset(value.benchmark?.matched_subset);
      } catch (failure) {
        if (!cancelled) setLoadError(failure instanceof Error ? failure.message : 'The tender is unavailable.');
      }
      if (!cancelled) timer = window.setTimeout(poll, 3000);
    }
    void poll();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [endpoint, tenderId]);

  /**
   * Citation list. Each linked citation is a button reading "Page N · section" followed by the verified excerpt;
   * regression scripts parse that text order, so keep it.
   */
  function showEvidence(evidence: TenderSource[]) {
    return evidence.map((source, index) => {
      const linked = documents.find(item => item.document_id === source.document_id);
      const active = !!pdfPage && activeSource === source;
      return <div key={`${source.document_id}-${source.page}-${index}`}
        className={cx('mt-2 rounded-lg border px-3 py-2 text-xs transition-colors', active ? 'border-line bg-accent/40' : 'border-hairline bg-subtle/70')}>
        {linked && <button type="button" className="inline-flex max-w-full items-center gap-1.5 font-semibold text-ink underline decoration-accent-strong decoration-2 underline-offset-2 hover:decoration-line" onClick={() => {
          setSelectedDoc(source.document_id);
          setPdfPage(source.page);
          setActiveSource(source);
        }}><Quote className="h-3 w-3 flex-shrink-0" aria-hidden /><span className="truncate">Page {source.page} · {source.section}</span></button>}
        <p className={cx('line-clamp-3 whitespace-pre-wrap text-[#4A524B]', linked && 'mt-1')}>{source.quote}</p>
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

  const selectDocument = (documentId: string) => {
    setSelectedDoc(documentId);
    setRequirements({});
    setDocumentTrace([]);
    setPdfPage(undefined);
  };
  const closeEvidence = () => { setPdfPage(undefined); setActiveSource(undefined); };
  const unindexed = attachments.filter(file => !documents.some(item => item.filename === file.file_name && item.state !== 'failed'));
  const evidenceOpen = document?.state === 'ready' && !!pdfPage;
  const shownSource = activeSource && document && activeSource.document_id === document.document_id && activeSource.page === pdfPage
    ? activeSource : undefined;
  const conversationStarted = messages.some(message => message.role === 'user');
  const requirementEntries = Object.entries(requirements);

  return (
    <div className="relative flex h-[calc(100vh-57px)] min-h-[520px] bg-canvas">
      {(navOpen || evidenceOpen) && <div className={cx('fixed inset-x-0 bottom-0 top-[57px] z-30 bg-ink/20', evidenceOpen ? 'xl:hidden' : 'lg:hidden')}
        aria-hidden onClick={() => { setNavOpen(false); if (evidenceOpen) closeEvidence(); }} />}

      {/* Document and section navigation. Drawer below lg. */}
      <aside aria-label="Tender documents"
        className={cx('flex w-[300px] flex-shrink-0 flex-col overflow-y-auto border-r border-hairline bg-surface',
          'fixed bottom-0 left-0 top-[57px] z-40 shadow-pop lg:static lg:z-auto lg:shadow-none',
          navOpen ? 'flex' : 'hidden lg:flex')}>
        <div className="flex items-start justify-between gap-2 border-b border-hairline px-4 py-4">
          <div className="min-w-0">
            <button type="button" onClick={() => navigate('/consult-os')}
              className="mb-2 inline-flex items-center gap-1 text-xs font-semibold text-muted hover:text-ink">
              <ArrowLeft className="h-3.5 w-3.5" /> All tenders
            </button>
            <p className="line-clamp-2 text-[15px] font-bold leading-snug text-ink" title={tenderName}>{tenderName}</p>
            <p className="mt-0.5 text-xs text-muted bt-num">{tenderId || DASH}</p>
          </div>
          <IconButton label="Close documents" className="lg:hidden" onClick={() => setNavOpen(false)}><X className="h-4 w-4" /></IconButton>
        </div>

        <NavSection title="Documents" aside={document && documentBadge(document.state)}>
          <div className="space-y-3 text-sm">
            {documents.length > 0 && <select aria-label="Indexed tender PDF" className="bt-input pr-8 text-[13px]" value={document?.document_id}
              onChange={event => selectDocument(event.target.value)}>
              {documents.map(item => <option key={item.document_id} value={item.document_id}>{item.filename}</option>)}
            </select>}
            {documents.length > 1 && <ul className="space-y-1">
              {documents.map(item => <li key={item.document_id}>
                <button type="button" onClick={() => selectDocument(item.document_id)}
                  className={cx('flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-[13px]',
                    item.document_id === document?.document_id ? 'bg-subtle font-semibold text-ink' : 'text-muted hover:bg-canvas hover:text-ink')}>
                  <span className="flex min-w-0 items-center gap-1.5"><FileText className="h-3.5 w-3.5 flex-shrink-0" /><span className="truncate">{item.filename}</span></span>
                  {documentBadge(item.state)}
                </button>
              </li>)}
            </ul>}
            {document?.progress && <div role="status" className="text-xs text-muted">
              <p>{document.progress.stage} · {document.progress.done} / {document.progress.total}</p>
              {document.progress.total > 0 && <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-subtle" aria-hidden>
                <div className="h-full rounded-full bg-lilac-ink/60" style={{ width: `${Math.min(100, Math.round(document.progress.done / document.progress.total * 100))}%` }} />
              </div>}
            </div>}
            {document?.state === 'ready' && <p className="text-xs text-muted bt-num">{document.page_count ?? DASH} pages · {document.chunk_count ?? DASH} indexed passages</p>}
            {document?.state === 'ready' && !!document.ocr_warnings?.length && <Notice tone="warning" className="px-3 py-2 text-xs">OCR incomplete on pages {document.ocr_warnings.join(', ')}</Notice>}
            {document?.error && <Notice tone="error" className="px-3 py-2 text-xs">{document.error}</Notice>}
            {documentError && <Notice tone="error" className="px-3 py-2 text-xs">{documentError}</Notice>}
            {loadError && <Notice tone="error" className="px-3 py-2 text-xs">{loadError}</Notice>}
            {document?.state === 'ready' && <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <button type="button" className="bt-link text-[13px]" onClick={() => { setPdfPage(1); setActiveSource(undefined); }}>Open PDF</button>
              {publisherUrl && <a href={publisherUrl} target="_blank" rel="noreferrer" className="bt-link inline-flex items-center gap-1 text-[13px]">Publisher’s PDF<ExternalLink className="h-3 w-3" /></a>}
            </div>}
            {unindexed.map(file =>
              <Button key={file.file_name} size="sm" className="w-full justify-start" disabled={documentBusy}
                icon={<FileText className="h-4 w-4" />} onClick={() => void indexAttachment(file.file_name)}>
                <span className="truncate">Index {file.file_name}</span>
              </Button>)}
            {!attachments.length && !documents.length && <p className="rounded-xl border border-dashed border-[#B9C0B6] p-3 text-[13px] text-muted">
              This tender has no PDF attachment. Upload the tender document below to index it before asking questions.
            </p>}
            <label className="block">
              <span className="bt-label">Tender PDF</span>
              <span className={cx('flex cursor-pointer items-center gap-2 rounded-btn border border-dashed border-[#B9C0B6] bg-canvas px-3 py-2 text-[13px] text-muted hover:border-line hover:text-ink',
                documentBusy && 'cursor-not-allowed opacity-60')}>
                {documentBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                <span className="truncate">{documentBusy ? 'Working…' : 'Upload a PDF'}</span>
                <input className="sr-only" type="file" accept="application/pdf,.pdf" disabled={documentBusy} onChange={event => {
                  const file = event.target.files?.[0];
                  if (file) void indexAttachment(file.name, file);
                  event.target.value = '';
                }} />
              </span>
            </label>
          </div>
        </NavSection>

        {document?.state === 'ready' && <>
          <NavSection title="Sections">
            <div className="flex flex-wrap gap-1.5 text-[13px]">
              {SECTION_GROUPS.map(group => <button key={group} type="button" aria-pressed={activeGroup === group && requirementEntries.length > 0}
                className={cx('rounded-full border px-3 py-1 font-semibold capitalize transition-colors disabled:opacity-50',
                  activeGroup === group && requirementEntries.length > 0 ? 'border-line bg-accent text-ink' : 'border-hairline bg-surface text-muted hover:border-line hover:text-ink')}
                disabled={documentBusy}
                onClick={() => { setActiveGroup(group); void readRequirements(group); setNavOpen(false); }}>{group}</button>)}
            </div>
            <label className="mt-3 block">
              <span className="bt-label">Section filter</span>
              <Input className="text-[13px]" value={sectionFilter} placeholder="e.g. Eligibility" onChange={e => setSectionFilter(e.target.value)} />
              <span className="bt-hint">Limits chat answers and clause search to matching sections.</span>
            </label>
          </NavSection>

          <NavSection title="Technical details">
            <div className="space-y-2">
              {benchmark && <Disclosure title="Reference tender benchmark" className="text-[13px]">
                {/* Reproduced from the frozen artifact. Scored excludes provider failures; attempted includes them. */}
                {Object.entries(benchmark).map(([profile, result]) => <p className="mt-1 text-xs text-muted" key={profile}>
                  {profile} · {result.scored ? `${result.correct}/${result.scored} correct of scored` : 'No answers scored'}
                  {' · '}{result.correct}/{result.total} of attempted
                  {result.scored < result.total && ` · ${result.total - result.scored} provider failures (not scored)`}
                  {' · '}{result.groq_input_tokens.toLocaleString()} input tokens
                </p>)}
                {matchedSubset && matchedSubset.questions > 0 && <p className="mt-2 text-xs text-muted" data-testid="matched-subset">
                  Comparable subset ({matchedSubset.questions} questions every scored profile answered):{' '}
                  {Object.entries(matchedSubset.correct).map(([profile, correct]) => `${profile} ${correct}/${matchedSubset.questions}`).join(', ')}.
                </p>}
              </Disclosure>}
              <Disclosure title="Retrieval and indexing trace" summary={documentTrace.length ? `${documentTrace.length} events` : undefined}>
                <div className="space-y-3">
                  <p className="text-xs text-muted">BidTrust indexes every page (PDFium text, SIE LightOnOCR for scans, BGE-M3 embeddings) before answering questions.</p>
                  <button type="button" className="bt-link text-[13px]" onClick={() => {
                    void evidenceRequest<{ trace: Trace[] }>(`${endpoint}/${document.document_id}/query`, { mode: 'trace' })
                      .then(value => setDocumentTrace(value.trace)).catch(error => setDocumentError(error.message));
                  }}>Show indexing trace</button>
                  {documentTrace.length > 0 && <TraceView trace={documentTrace} />}
                </div>
              </Disclosure>
            </div>
          </NavSection>
        </>}
      </aside>

      {/* Source evidence panel. Placed before the conversation in the DOM so page text never follows chat answers. */}
      {evidenceOpen && document && <aside aria-label="Source evidence"
        className="fixed bottom-0 right-0 top-[57px] z-40 flex w-full max-w-[460px] flex-col border-l-[1.5px] border-line bg-surface shadow-pop xl:static xl:order-last xl:z-auto xl:w-[420px] xl:max-w-none xl:flex-shrink-0 xl:border-l xl:border-hairline xl:shadow-none 2xl:w-[480px]">
        <div className="flex items-start justify-between gap-3 border-b border-hairline px-4 py-3">
          <div className="min-w-0">
            <p className="text-xs font-semibold text-muted">Source evidence</p>
            <p className="truncate text-sm font-bold text-ink" title={document.filename}>{document.filename}</p>
          </div>
          <div className="flex flex-shrink-0 items-center gap-2">
            <Badge tone="outline" dot={false} className="bt-num">p. {pdfPage}{document.page_count ? ` of ${document.page_count}` : ''}</Badge>
            <IconButton label="Close source" onClick={closeEvidence}><X className="h-4 w-4" /></IconButton>
          </div>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
          {shownSource ? <div className="rounded-xl border-[1.5px] border-line bg-mint px-3.5 py-3">
            <p className="flex items-center gap-1.5 text-xs font-semibold text-[#245A2B]"><Quote className="h-3.5 w-3.5" />Verified excerpt · {shownSource.section || DASH}</p>
            <p className="mt-1.5 whitespace-pre-wrap text-[13px] leading-relaxed text-ink">{shownSource.quote}</p>
          </div> : <p className="text-xs text-muted">Showing the PDF from the first page. Open a citation in the conversation to see its verified excerpt.</p>}
          <iframe title="Tender source page" key={`${document.document_id}-${pdfPage}`}
            className="min-h-[420px] w-full flex-1 rounded-xl border border-hairline bg-subtle" src={documentUrl(`${document.url}#page=${pdfPage}`)} />
          <button type="button" className="bt-link self-start text-[13px]" onClick={() => {
            void evidenceRequest<{ tables: typeof tables }>(`${endpoint}/${document.document_id}/query`, { mode: 'tables', page: pdfPage })
              .then(value => setTables(value.tables)).catch(error => setDocumentError(error.message));
          }}>Extract tables from page {pdfPage}</button>
          {tables && (tables.length ? tables.map((table, index) => <div key={index} className="overflow-auto rounded-lg border border-hairline">
            <table className="w-full text-xs"><tbody>{table.map((row, rowIndex) => <tr key={rowIndex} className="border-b border-hairline last:border-b-0">
              {row.map((cell, cellIndex) => <td key={cellIndex} className="border-r border-hairline p-1.5 last:border-r-0">{cell}</td>)}
            </tr>)}</tbody></table>
          </div>) : <p className="text-xs text-muted">No structured tables detected on this page.</p>)}
        </div>
      </aside>}

      {/* Conversation workspace */}
      <section aria-label="Tender consultation" className="flex min-w-0 flex-1 flex-col">
        <div className="flex flex-shrink-0 items-center justify-between gap-3 border-b border-hairline bg-canvas px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <IconButton label="Show documents" className="flex-shrink-0 border border-hairline bg-surface lg:hidden" onClick={() => setNavOpen(true)}>
              <PanelLeft className="h-4 w-4" />
            </IconButton>
            <div className="min-w-0">
              <h1 className="truncate text-[15px] font-bold text-ink">Tender Intelligence</h1>
              <p className="truncate text-xs text-muted">Answers cite pages of this tender&apos;s indexed PDF</p>
            </div>
          </div>
          <StatusBadge className="flex-shrink-0" status={document?.state === 'ready' ? 'ready' : documents.length ? 'indexing' : 'not_indexed'}
            label={document?.state === 'ready' ? 'Tender index ready' : documents.length ? 'Indexing tender' : 'No index yet'} />
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-6">
          <div className="mx-auto w-full max-w-3xl space-y-5">
            {activeGroup && (documentBusy || requirementEntries.length > 0) && <section className="bt-panel p-4">
              <div className="flex items-center justify-between gap-3">
                <h2 className="bt-h3 capitalize">{activeGroup} requirements</h2>
                {documentBusy ? <span className="inline-flex items-center gap-1.5 text-xs text-muted"><Loader2 className="h-3.5 w-3.5 animate-spin" />Reading the indexed PDF…</span>
                  : <button type="button" className="text-xs font-semibold text-muted hover:text-ink" onClick={() => setActiveGroup('')}>Hide</button>}
              </div>
              {!documentBusy && <div className="mt-3 grid gap-3 sm:grid-cols-2">
                {requirementEntries.map(([field, value]) => <section key={field} className="rounded-xl border border-hairline p-3 text-sm">
                  <h3 className="text-xs font-semibold capitalize text-muted">{field.replace(/_/g, ' ')}</h3>
                  <p className="mt-0.5 font-semibold text-ink">{value.value || 'Unknown'}</p>
                  {value.mandatory === true && <p className="mt-0.5 text-xs text-muted">Mandatory according to the cited wording</p>}
                  {value.mandatory === false && <p className="mt-0.5 text-xs text-muted">Optional or preferred according to the cited wording</p>}
                  {showEvidence(value.evidence)}
                </section>)}
              </div>}
            </section>}

            {messages.map((message) => message.role === 'user' ? (
              <div key={message.id} className="flex justify-end">
                <div className="max-w-[85%] rounded-2xl rounded-br-md bg-line px-4 py-2.5 text-white sm:max-w-[75%]">
                  <p className="whitespace-pre-wrap text-sm">{message.content}</p>
                  <span className="mt-1 block text-right text-[11px] text-white/60">
                    {message.timestamp.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                  </span>
                </div>
              </div>
            ) : (
              <div key={message.id} className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full border-[1.5px] border-line bg-lilac text-lilac-ink" aria-hidden>
                  <Sparkles className="h-4 w-4" />
                </span>
                <div className="min-w-0 max-w-[92%] flex-1 rounded-2xl rounded-tl-md border border-hairline bg-surface px-4 py-3 text-ink">
                  <div className="max-w-none">
                    <ReactMarkdown
                      components={{
                        p: ({ children }) => <p className="mb-2 text-sm leading-relaxed last:mb-0">{children}</p>,
                        ul: ({ children }) => <ul className="mb-2 list-disc space-y-1 pl-5 text-sm">{children}</ul>,
                        ol: ({ children }) => <ol className="mb-2 list-decimal space-y-1 pl-5 text-sm">{children}</ol>,
                        li: ({ children }) => <li className="text-sm">{children}</li>,
                        strong: ({ children }) => <strong className="font-bold text-ink">{children}</strong>,
                        h1: ({ children }) => <h1 className="mb-2 text-base font-bold">{children}</h1>,
                        h2: ({ children }) => <h2 className="mb-2 text-[15px] font-bold">{children}</h2>,
                        h3: ({ children }) => <h3 className="mb-1 text-sm font-semibold">{children}</h3>,
                        code: ({ children }) => <code className="rounded bg-subtle px-1 py-0.5 text-xs">{children}</code>,
                      }}
                    >
                      {message.content}
                    </ReactMarkdown>
                    {!!message.evidence?.length && <div className="mt-3 border-t border-hairline pt-1">{showEvidence(message.evidence)}</div>}
                  </div>
                  <span className="mt-2 block text-[11px] text-muted">
                    {message.timestamp.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                  </span>
                </div>
              </div>
            ))}

            {!conversationStarted && !isTyping && <div className="pl-11">
              <p className="mb-2 text-xs font-semibold text-muted">Suggested questions</p>
              <div className="grid gap-2 sm:grid-cols-2">
                {suggestedQuestions.map(question => <button key={question} type="button" onClick={() => setUserInput(question)}
                  className="rounded-xl border border-hairline bg-surface px-3.5 py-2.5 text-left text-[13px] font-medium text-ink transition-colors hover:border-line">
                  {question}
                </button>)}
              </div>
            </div>}

            {isTyping && (
              <div className="flex items-start gap-3" role="status">
                <span className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full border-[1.5px] border-line bg-lilac text-lilac-ink" aria-hidden>
                  <Sparkles className="h-4 w-4" />
                </span>
                <div className="flex items-center gap-2 rounded-2xl rounded-tl-md border border-dashed border-[#C9BEE0] bg-lilac/50 px-4 py-3 text-sm text-lilac-ink">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {searchOnly ? 'Searching the indexed clauses…' : 'Retrieving passages and drafting a cited answer…'}
                </div>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>
        </div>

        {/* Chat input, always visible at the bottom of the workspace */}
        <div className="flex-shrink-0 border-t border-hairline bg-canvas px-4 py-3 sm:px-6">
          <div className="mx-auto w-full max-w-3xl rounded-2xl border-[1.5px] border-line bg-surface focus-within:ring-2 focus-within:ring-accent-strong">
            <textarea
              value={userInput}
              onChange={(e) => setUserInput(e.target.value)}
              onKeyPress={handleKeyPress}
              placeholder={searchOnly ? 'Search clauses by keyword or phrase…' : 'Ask about technical specs, costs, risks, vendors, or any tender details...'}
              rows={2}
              aria-label={searchOnly ? 'Clause search' : 'Question'}
              className="block w-full resize-none rounded-2xl bg-transparent px-4 pb-1 pt-3 text-sm text-ink placeholder:text-muted focus:outline-none"
            />
            <div className="flex flex-wrap items-center justify-between gap-2 px-3 pb-2.5">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <label className={cx('inline-flex cursor-pointer items-center gap-2 rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors',
                  searchOnly ? 'border-line bg-accent text-ink' : 'border-hairline text-muted hover:text-ink')}>
                  <input type="checkbox" className="h-3.5 w-3.5 accent-[#26372D]" checked={searchOnly} onChange={e => setSearchOnly(e.target.checked)} />
                  Search clauses using the chat input
                </label>
                {sectionFilter && <Badge tone="outline" dot={false} title="Section filter">Section: {sectionFilter}</Badge>}
              </div>
              <Button variant="primary" size="sm" onClick={() => void handleSendMessage()} disabled={!userInput.trim() || isTyping}
                icon={<Send className="h-4 w-4" />}>
                Send
              </Button>
            </div>
          </div>
          <p className="mx-auto mt-1.5 max-w-3xl text-[11px] text-muted">Press Enter to send, Shift+Enter for new line</p>
        </div>
      </section>
    </div>
  );
}
