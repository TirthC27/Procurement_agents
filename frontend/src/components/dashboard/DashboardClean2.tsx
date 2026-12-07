import { useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowRight, Award, CalendarClock, ClipboardList, CloudOff, FilePlus2, FileSearch, FileText, HelpCircle,
  MessagesSquare, PhoneCall, Plus, Scale,
} from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import { formatPaise } from '../../services/http';
import { activeSubmissions, PHASE_LABEL, TenderRow, tenderPhase, useTenderOverview } from '../../hooks/useTenderOverview';
import {
  Badge, ButtonLink, Card, cx, daysUntil, EmptyState, ErrorState, formatDay, LoadingState, Metric, Page, Spinner, TableFrame,
} from '../ui';

const QUICK_ACTIONS = [
  { title: 'Create Tender', text: 'Publish requirements and catalogue line items.', href: '/tender-manager/create', icon: FilePlus2 },
  { title: 'Analyze Quotations', text: 'Review supplier evaluations by stage.', href: '/tender-manager?status=evaluation', icon: Scale },
  { title: 'Negotiate with Supplier', text: 'Voice note or live call to revise a quote.', href: '/procure-os', icon: PhoneCall },
  { title: 'Consult Tender Documents', text: 'Ask the tender PDF, with cited pages.', href: '/consult-os', icon: MessagesSquare },
];

const phaseTone = { draft: 'neutral', active: 'green', evaluation: 'yellow', awarded: 'accent' } as const;
const DEADLINE_DAYS = 7;

type Attention = { key: string; icon: JSX.Element; title: string; detail: string; href: string; tone: 'yellow' | 'neutral' | 'lilac' | 'green' };

function greeting() {
  const hour = new Date().getHours();
  return hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening';
}

export const DashboardClean = () => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { tenders, loading, detailsLoading, error } = useTenderOverview();

  const metrics = useMemo(() => ({
    active: tenders.filter(t => t.stage === 'live' && !t.award).length,
    review: tenders.filter(t => tenderPhase(t) === 'evaluation').length,
    awarded: tenders.filter(t => tenderPhase(t) === 'awarded').length,
  }), [tenders]);

  const recent = useMemo(() => [...tenders]
    .sort((a, b) => b.tender_id.localeCompare(a.tender_id, undefined, { numeric: true }))
    .slice(0, 8), [tenders]);

  // Only items that exist in the data are listed. Awarded tenders need no further attention.
  const attention = useMemo(() => {
    const items: Attention[] = [];
    for (const tender of tenders) {
      if (tenderPhase(tender) === 'awarded') continue;
      const active = activeSubmissions(tender);
      const href = `/tender-manager/${encodeURIComponent(tender.tender_id)}`;
      const names = (rows: typeof active) => rows.map(row => row.vendor_name || row.submission_id).join(', ');
      const clarification = active.filter(row => row.category === 'clarification');
      const provider = active.filter(row => row.category === 'provider_pending');
      const finalReview = active.filter(row => row.category === 'eligible' && row.current_stage === 5);
      if (clarification.length) items.push({ key: `${tender.tender_id}-c`, tone: 'yellow', icon: <HelpCircle className="h-4 w-4" />, href,
        title: `${clarification.length} supplier${clarification.length > 1 ? 's' : ''} need clarification`, detail: `${tender.tender_id} · ${names(clarification)}` });
      if (provider.length) items.push({ key: `${tender.tender_id}-p`, tone: 'neutral', icon: <CloudOff className="h-4 w-4" />, href,
        title: `${provider.length} evaluation${provider.length > 1 ? 's' : ''} awaiting a model provider`, detail: `${tender.tender_id} · ${names(provider)}` });
      if (finalReview.length) items.push({ key: `${tender.tender_id}-f`, tone: 'green', icon: <ClipboardList className="h-4 w-4" />, href,
        title: 'Pending final review', detail: `${tender.tender_id} · ${names(finalReview)}` });
      const days = daysUntil(tender.end_date);
      if (tender.stage === 'live' && days != null && days >= 0 && days <= DEADLINE_DAYS) items.push({ key: `${tender.tender_id}-d`, tone: 'yellow',
        icon: <CalendarClock className="h-4 w-4" />, href, title: days === 0 ? 'Closes today' : `Closes in ${days} day${days > 1 ? 's' : ''}`,
        detail: `${tender.tender_id} · ${tender.title}` });
    }
    return items;
  }, [tenders]);

  const submissionCell = (tender: TenderRow) => {
    if (!tender.submissions) return detailsLoading ? <Spinner className="h-4 w-4" /> : '—';
    const active = activeSubmissions(tender).length;
    return <span className="bt-num">{active}</span>;
  };

  return (
    <Page>
      <section className="mb-8 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="bt-h1">{greeting()}, {user?.fullName || 'there'}.</h1>
          <p className="mt-1.5 text-[15px] text-muted">Manage procurement, evaluate suppliers and make informed decisions.</p>
        </div>
        <ButtonLink to="/tender-manager/create" variant="primary" icon={<Plus className="h-4 w-4" />}>Create Tender</ButtonLink>
      </section>

      <section aria-label="Quick actions" className="mb-8 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {QUICK_ACTIONS.map(({ title, text, href, icon: Icon }) => (
          <Link key={title} to={href} className="group flex items-start gap-3.5 rounded-card border border-hairline bg-surface p-4 transition-colors hover:border-line">
            <span className="flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-xl border-[1.5px] border-line bg-canvas text-ink transition-colors group-hover:bg-accent">
              <Icon className="h-[18px] w-[18px]" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="flex items-center justify-between gap-2 text-[15px] font-bold text-ink">
                {title}<ArrowRight className="h-4 w-4 flex-shrink-0 text-muted transition-transform group-hover:translate-x-0.5 group-hover:text-ink" />
              </span>
              <span className="mt-0.5 block text-[13px] text-muted">{text}</span>
            </span>
          </Link>
        ))}
      </section>

      <section aria-label="Procurement overview" className="mb-8 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <Metric label="Active tenders" hint="Live and not yet awarded" value={loading ? '—' : metrics.active} icon={<FileText className="h-[18px] w-[18px]" />} tone="mint"
          onClick={() => navigate('/tender-manager?status=active')} />
        <Metric label="Awaiting review" hint={detailsLoading ? 'Counting submissions…' : 'Live tenders with supplier submissions'} value={loading || detailsLoading ? '—' : metrics.review}
          icon={<FileSearch className="h-[18px] w-[18px]" />} tone="butter" onClick={() => navigate('/tender-manager?status=evaluation')} />
        <Metric label="Awarded tenders" hint="Closed by a simulated award" value={loading ? '—' : metrics.awarded} icon={<Award className="h-[18px] w-[18px]" />}
          onClick={() => navigate('/tender-manager?status=awarded')} />
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Card strong as="section" className="min-w-0 overflow-hidden">
          <div className="flex items-center justify-between gap-3 px-5 pb-3 pt-5">
            <div>
              <h2 className="bt-h2">Recent tenders</h2>
              <p className="text-[13px] text-muted">Latest tenders by reference</p>
            </div>
            <Link to="/tender-manager" className="bt-link text-[13px]">View all</Link>
          </div>
          {loading ? <LoadingState label="Loading tenders…" /> : error ? <ErrorState title="Tenders could not be loaded" message={error} />
            : recent.length === 0 ? <EmptyState icon={<FileText className="h-5 w-5" />} title="No tenders yet" description="Create a tender to start receiving supplier quotations."
              action={<ButtonLink to="/tender-manager/create" variant="primary" size="sm">Create Tender</ButtonLink>} />
            : (
              <TableFrame>
                <table className="bt-table">
                  <thead>
                    <tr><th>Tender</th><th>Stage</th><th className="!text-right">Submissions</th><th>Closing date</th><th><span className="sr-only">Action</span></th></tr>
                  </thead>
                  <tbody>
                    {recent.map(tender => {
                      const phase = tenderPhase(tender);
                      const href = `/tender-manager/${encodeURIComponent(tender.tender_id)}`;
                      return (
                        <tr key={tender.tender_id} className="bt-row-link" onClick={() => navigate(href)}>
                          <td className="max-w-[360px]">
                            <p className="truncate font-semibold text-ink">{tender.title}</p>
                            <p className="truncate text-xs text-muted">
                              {tender.tender_id}
                              {tender.award && <> · Awarded to {tender.award.supplier_name} · {formatPaise(tender.award.amount_paise)}</>}
                            </p>
                          </td>
                          <td><Badge tone={phaseTone[phase]}>{PHASE_LABEL[phase]}</Badge></td>
                          <td className="text-right">{submissionCell(tender)}</td>
                          <td className="whitespace-nowrap bt-num">{formatDay(tender.end_date)}</td>
                          <td className="text-right">
                            <Link to={href} onClick={event => event.stopPropagation()} className="inline-flex items-center gap-1 text-[13px] font-semibold text-ink hover:underline">
                              Open<ArrowRight className="h-3.5 w-3.5" />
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

        <Card as="aside" className="h-fit p-5">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="bt-h2">Requires attention</h2>
            {!detailsLoading && attention.length > 0 && <Badge tone="yellow" dot={false}>{attention.length}</Badge>}
          </div>
          {detailsLoading ? <LoadingState label="Checking evaluations…" className="py-8" />
            : attention.length === 0 ? <EmptyState className="py-8" title="Nothing needs attention" description="No clarifications, provider waits, final reviews or deadlines in the next 7 days." />
            : (
              <ul className="-mx-2 space-y-1">
                {attention.map(item => (
                  <li key={item.key}>
                    <Link to={item.href} className="flex items-start gap-3 rounded-xl px-2 py-2.5 transition-colors hover:bg-canvas">
                      <span className={cx('mt-0.5 flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg',
                        item.tone === 'yellow' ? 'bg-butter text-butter-ink' : item.tone === 'green' ? 'bg-mint text-[#245A2B]' : 'bg-subtle text-[#4A524B]')}>{item.icon}</span>
                      <span className="min-w-0">
                        <span className="block text-sm font-semibold text-ink">{item.title}</span>
                        <span className="block truncate text-xs text-muted">{item.detail}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
        </Card>
      </div>
    </Page>
  );
};
