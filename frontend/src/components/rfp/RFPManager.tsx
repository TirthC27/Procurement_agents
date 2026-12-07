import { useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowDownUp, Award, FileText, Pencil, Plus, Search, X } from 'lucide-react';
import { formatPaise } from '../../services/http';
import { activeSubmissions, indexState, PHASE_LABEL, TenderRow, tenderPhase, useTenderOverview } from '../../hooks/useTenderOverview';
import {
  Badge, ButtonLink, Card, EmptyState, ErrorState, formatDay, formatRupees, IconButton, Input, LoadingState, Page, PageHeader,
  Segmented, Select, Spinner, StatusBadge, TableFrame,
} from '../ui';

const FILTERS = [
  { id: 'all', label: 'All tenders' },
  { id: 'draft', label: 'Draft' },
  { id: 'active', label: 'Active' },
  { id: 'evaluation', label: 'Under evaluation' },
  { id: 'awarded', label: 'Awarded' },
] as const;
type Filter = typeof FILTERS[number]['id'];
type SortKey = 'reference' | 'value' | 'closing' | 'stage';
const phaseTone = { draft: 'neutral', active: 'green', evaluation: 'yellow', awarded: 'accent' } as const;
const phaseOrder = ['draft', 'active', 'evaluation', 'awarded'];

const RFPManager = () => {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const requested = params.get('status');
  const filter: Filter = FILTERS.some(item => item.id === requested) ? requested as Filter : 'all';
  const [query, setQuery] = useState('');
  const [sortBy, setSortBy] = useState<SortKey>('reference');
  const [descending, setDescending] = useState(true);
  const { tenders, loading, detailsLoading, error } = useTenderOverview({ documents: true });

  const setFilter = (id: string) => setParams(id === 'all' ? {} : { status: id }, { replace: true });
  const counts = useMemo(() => Object.fromEntries(FILTERS.map(item => [item.id,
    item.id === 'all' ? tenders.length : tenders.filter(t => tenderPhase(t) === item.id).length])), [tenders]);

  const rows = useMemo(() => {
    const text = query.trim().toLowerCase();
    const filtered = tenders.filter(tender => (filter === 'all' || tenderPhase(tender) === filter)
      && (!text || [tender.title, tender.description, tender.tender_id].some(value => value?.toLowerCase().includes(text))));
    const compare = (a: TenderRow, b: TenderRow) => {
      switch (sortBy) {
        case 'value': return (a.amount || 0) - (b.amount || 0);
        case 'closing': return (a.end_date || '').localeCompare(b.end_date || '');
        case 'stage': return phaseOrder.indexOf(tenderPhase(a)) - phaseOrder.indexOf(tenderPhase(b));
        default: return a.tender_id.localeCompare(b.tender_id, undefined, { numeric: true });
      }
    };
    return filtered.sort((a, b) => (descending ? -1 : 1) * compare(a, b));
  }, [tenders, filter, query, sortBy, descending]);

  const indexCell = (tender: TenderRow) => {
    const state = indexState(tender);
    if (!state) return detailsLoading ? <Spinner className="h-4 w-4" /> : <span className="text-muted">—</span>;
    return <StatusBadge status={state} label={state === 'failed' ? 'Index failed' : undefined} />;
  };

  return (
    <Page>
      <PageHeader title="Tenders" description="Publish tenders, receive supplier quotations and move evaluations through to award."
        actions={<ButtonLink to="/tender-manager/create" variant="primary" icon={<Plus className="h-4 w-4" />}>Create Tender</ButtonLink>} />

      <div className="mb-4 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <Segmented ariaLabel="Filter tenders by stage" value={filter} onChange={setFilter}
          items={FILTERS.map(item => ({ id: item.id, label: item.label,
            badge: <span className="text-xs font-medium text-muted bt-num">{item.id === 'evaluation' && detailsLoading ? '…' : counts[item.id]}</span> }))} />
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[220px] flex-1 lg:w-72 lg:flex-none">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
            <Input aria-label="Search tenders" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search title, reference or description" className="!pl-9 !pr-9" />
            {query && <button type="button" aria-label="Clear search" onClick={() => setQuery('')} className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted hover:text-ink"><X className="h-4 w-4" /></button>}
          </div>
          <Select aria-label="Sort tenders" value={sortBy} onChange={event => setSortBy(event.target.value as SortKey)} className="!w-auto">
            <option value="reference">Sort by reference</option>
            <option value="value">Sort by value</option>
            <option value="closing">Sort by closing date</option>
            <option value="stage">Sort by stage</option>
          </Select>
          <IconButton label={descending ? 'Descending order' : 'Ascending order'} onClick={() => setDescending(!descending)} className="border border-hairline bg-surface">
            <ArrowDownUp className="h-4 w-4" />
          </IconButton>
        </div>
      </div>

      <Card strong className="overflow-hidden">
        {loading ? <LoadingState label="Loading tenders…" />
          : error ? <ErrorState title="Tenders could not be loaded" message={error} />
          : rows.length === 0 ? (
            <EmptyState icon={<FileText className="h-5 w-5" />}
              title={tenders.length ? 'No tenders match' : 'No tenders yet'}
              description={tenders.length ? 'Try a different stage or search term.' : 'Create a tender to start receiving supplier quotations.'}
              action={tenders.length
                ? <button type="button" className="bt-link text-sm" onClick={() => { setQuery(''); setFilter('all'); }}>Clear filters</button>
                : <ButtonLink to="/tender-manager/create" variant="primary" size="sm">Create Tender</ButtonLink>} />
          ) : (
            <TableFrame>
              <table className="bt-table">
                <thead>
                  <tr>
                    <th>Tender</th><th>Status</th><th className="!text-right">Estimated value</th><th>Closing date</th>
                    <th className="!text-right">Submissions</th><th>Documents</th><th><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(tender => {
                    const phase = tenderPhase(tender);
                    const href = `/tender-manager/${encodeURIComponent(tender.tender_id)}`;
                    return (
                      <tr key={tender.tender_id} className="bt-row-link" onClick={() => navigate(href)}>
                        <td className="min-w-[260px] max-w-[420px]">
                          <p className="truncate font-semibold text-ink">{tender.title}</p>
                          <p className="truncate text-xs text-muted">{tender.tender_id}</p>
                          {tender.award && (
                            <p className="mt-1 flex items-center gap-1.5 text-xs font-medium text-[#245A2B]">
                              <Award className="h-3.5 w-3.5 flex-shrink-0" />
                              <span className="truncate">Awarded to {tender.award.supplier_name} · <span className="bt-num">{formatPaise(tender.award.amount_paise)}</span></span>
                            </p>
                          )}
                        </td>
                        <td><Badge tone={phaseTone[phase]}>{PHASE_LABEL[phase]}</Badge></td>
                        <td className="whitespace-nowrap text-right bt-num">{formatRupees(tender.amount)}</td>
                        <td className="whitespace-nowrap bt-num">{formatDay(tender.end_date)}</td>
                        <td className="text-right bt-num">{tender.submissions ? activeSubmissions(tender).length : detailsLoading ? <Spinner className="ml-auto h-4 w-4" /> : '—'}</td>
                        <td>{indexCell(tender)}</td>
                        <td className="whitespace-nowrap text-right">
                          <Link to={`/tender-manager/update/${encodeURIComponent(tender.tender_id)}`} onClick={event => event.stopPropagation()}
                            title="Edit tender" aria-label={`Edit ${tender.tender_id}`}
                            className="inline-flex h-8 w-8 items-center justify-center rounded-btn text-muted hover:bg-subtle hover:text-ink">
                            <Pencil className="h-4 w-4" />
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </TableFrame>
          )}
      </Card>
      {!loading && !error && rows.length > 0 && (
        <p className="mt-3 text-xs text-muted">Showing {rows.length} of {tenders.length} tenders. Submissions count each supplier's active quotation once.</p>
      )}
    </Page>
  );
};

export default RFPManager;
