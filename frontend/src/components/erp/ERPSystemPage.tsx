import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, ReceiptText, RefreshCw } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import apiService from '../../services/api';
import { useAuth } from '../../contexts/AuthContext';
import { formatDate, formatPaise } from '../../services/http';
import {
  Badge, Button, Card, CardHeader, cx, DASH, EmptyState, KeyValue, LoadingState, Notice, Page, PageHeader, Step, Stepper, TableFrame, Tone,
} from '../ui';

interface PurchaseOrder {
  po_id: string; run_id: string; scenario: string; supplier_id: string; supplier_name: string;
  tender_id: string | null; submission_id: string | null; award_id: string | null; total_paise: number;
  approved_by: string | null; issued_at: string; status: string; void_reason: string | null;
  history: { from: string; to: string; by: string; at: string }[];
}

const nextAction: Record<string, string> = {
  issued: 'Record supplier acknowledgement', acknowledged: 'Record goods receipt', goods_received: 'Match invoice',
};
const statusBadge: Record<string, { tone: Tone; label: string }> = {
  issued: { tone: 'neutral', label: 'Issued' },
  acknowledged: { tone: 'neutral', label: 'Acknowledged' },
  goods_received: { tone: 'green', label: 'Goods received' },
  invoice_matched: { tone: 'green', label: 'Invoice matched' },
  voided: { tone: 'outline', label: 'Voided' },
};
const FLOW = [
  { id: 'issued', label: 'Issued' },
  { id: 'acknowledged', label: 'Acknowledged' },
  { id: 'goods_received', label: 'Goods received' },
  { id: 'invoice_matched', label: 'Invoice' },
];
const humanStatus = (status: string) => statusBadge[status]?.label || status.replace(/_/g, ' ');

function OrderStatus({ status }: { status: string }) {
  const known = statusBadge[status];
  return <Badge tone={known?.tone || 'neutral'}>{known?.label || humanStatus(status)}</Badge>;
}

/** Steps reflect the stored status only. A voided order shows no step as reached beyond what its history records. */
function timeline(order: PurchaseOrder): Step[] {
  const reached = new Set([order.status, ...order.history.map(event => event.to), 'issued']);
  const index = FLOW.findIndex(step => step.id === order.status);
  return FLOW.map((step, position) => {
    const event = order.history.find(row => row.to === step.id);
    const hint = step.id === 'issued' ? `Issued ${formatDate(order.issued_at)}` : event ? `${event.by} · ${formatDate(event.at)}` : undefined;
    if (index >= 0) {
      const done = position < index || (position === index && order.status === 'invoice_matched');
      return { id: step.id, label: step.label, hint, state: done ? 'done' : position === index ? 'current' : 'upcoming' };
    }
    return { id: step.id, label: step.label, hint, state: reached.has(step.id) ? 'done' : 'upcoming' };
  });
}

/** Simulated ERP ledger for the purchase orders issued by the human approval workflow. */
export const ERPSystemPage = () => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [selectedId, setSelectedId] = useState('');

  const load = useCallback(() => {
    setLoading(true);
    apiService.getPurchaseOrders()
      .then((value: { orders: PurchaseOrder[] }) => setOrders(value.orders))
      .catch((failure: Error) => setError(failure.message))
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);

  async function advance(order: PurchaseOrder) {
    setBusy(order.po_id);
    setError('');
    try {
      const updated: PurchaseOrder = await apiService.advancePurchaseOrder(order.po_id, user?.fullName || 'Demo reviewer');
      setOrders(current => current.map(row => row.po_id === updated.po_id ? updated : row));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The ERP event could not be recorded.');
    } finally { setBusy(''); }
  }

  const active = orders.filter(order => order.status !== 'voided');
  const selected = orders.find(order => order.po_id === selectedId) || orders[0];

  const actionFor = (order: PurchaseOrder, size: 'sm' | 'md' = 'sm') => nextAction[order.status]
    ? <Button size={size} variant="primary" loading={busy === order.po_id}
      onClick={event => { event.stopPropagation(); void advance(order); }}>{nextAction[order.status]}</Button>
    : order.status === 'invoice_matched'
      ? <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[#245A2B]"><CheckCircle2 className="h-4 w-4" /> Closed</span>
      : <span className="text-[13px] text-muted">{DASH}</span>;

  return (
    <Page>
      <PageHeader
        title="Purchase Orders"
        description="Track approved procurement orders and simulated fulfilment."
        meta={<>
          <Badge tone="outline" dot={false}>Simulated ERP</Badge>
          {!loading && <span>{orders.length} order{orders.length === 1 ? '' : 's'} · {active.length} not voided</span>}
        </>}
        actions={<Button icon={<RefreshCw className="h-4 w-4" />} onClick={load} disabled={loading}>Refresh</Button>}
      />

      <Notice tone="info" className="mb-6">
        These are simulated transactions in a mock ERP ledger. Recording an event only updates BidTrust; no real order, payment or message is sent.
      </Notice>
      {error && <Notice tone="error" className="mb-6">{error}</Notice>}

      <Card strong className="overflow-hidden">
        <CardHeader title="Order ledger" description="Select an order to see its fulfilment timeline." className="p-5" />
        {loading && !orders.length ? <LoadingState className="border-t border-hairline" /> : orders.length === 0 ? (
          <EmptyState className="border-t border-hairline" icon={<ReceiptText className="h-5 w-5" />} title="No simulated purchase orders yet"
            description="Approve an eligible quotation in Hackathon Demo, Procure OS or a tender Award Decision." />
        ) : (
          <TableFrame className="border-t border-hairline">
            <table className="bt-table min-w-[1040px]">
              <thead><tr>
                <th>PO ID</th><th>Tender</th><th>Supplier</th><th className="text-right">Approved amount</th><th>Status</th><th>Award reference</th><th>Next action</th>
              </tr></thead>
              <tbody>
                {orders.map(order => (
                  <tr key={order.po_id} onClick={() => setSelectedId(order.po_id)}
                    className={cx('bt-row-link', selected?.po_id === order.po_id && 'bg-canvas')}>
                    <td>
                      <p className="whitespace-nowrap font-semibold text-ink">{order.po_id}</p>
                      <p className="text-xs capitalize text-muted">{order.scenario?.replace(/[_-]/g, ' ') || DASH}</p>
                    </td>
                    <td className="whitespace-nowrap">{order.tender_id || DASH}</td>
                    <td className="whitespace-nowrap">
                      <button type="button" className="text-left font-semibold text-ink hover:underline"
                        onClick={event => { event.stopPropagation(); navigate(`/vendor/${order.supplier_id}`); }}>{order.supplier_name}</button>
                      <p className="text-xs text-muted">{order.supplier_id}</p>
                    </td>
                    <td className="bt-num text-right font-semibold">{formatPaise(order.total_paise)}</td>
                    <td><OrderStatus status={order.status} /></td>
                    <td className="whitespace-nowrap">{order.award_id || <span className="text-muted">{DASH}</span>}</td>
                    <td className="whitespace-nowrap">{actionFor(order)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableFrame>
        )}
      </Card>

      {selected && <Card strong className="mt-6 p-6">
        <CardHeader title={`Order ${selected.po_id}`} description={`Simulated purchase order for ${selected.supplier_name}`}
          actions={<><OrderStatus status={selected.status} />{actionFor(selected, 'md')}</>} />

        {selected.status === 'voided'
          ? <Notice tone="warning" className="mt-5" title="This order was voided">{selected.void_reason || 'No reason was recorded.'}</Notice>
          : <Stepper className="mt-5" steps={timeline(selected)} />}

        <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-5 md:grid-cols-4">
          <KeyValue label="Tender" value={selected.tender_id ? <Link className="hover:underline" to={`/tender-manager/${selected.tender_id}`}>{selected.tender_id}</Link> : DASH} />
          <KeyValue label="Award reference" value={selected.award_id || DASH} />
          <KeyValue label="Approved amount" value={formatPaise(selected.total_paise)} />
          <KeyValue label="Approved by" value={selected.approved_by || DASH} />
          <KeyValue label="Supplier" value={<Link className="hover:underline" to={`/vendor/${selected.supplier_id}`}>{selected.supplier_name}</Link>} />
          <KeyValue label="Submission" value={selected.submission_id || DASH} />
          <KeyValue label="Issued" value={formatDate(selected.issued_at)} />
          <KeyValue label="Source" value={<span className="capitalize">{selected.scenario?.replace(/[_-]/g, ' ') || DASH}</span>} />
        </dl>

        <div className="mt-6">
          <h3 className="bt-h3">Recorded events</h3>
          <ol className="mt-3 space-y-2.5">
            <li className="flex flex-wrap items-baseline gap-x-3 text-sm">
              <span className="font-semibold text-ink">Issued</span>
              <span className="text-[13px] text-muted">{selected.approved_by || DASH} · {formatDate(selected.issued_at)}</span>
            </li>
            {selected.history.map(event => <li key={`${event.at}-${event.to}`} className="flex flex-wrap items-baseline gap-x-3 text-sm">
              <span className="font-semibold text-ink">{humanStatus(event.from)} → {humanStatus(event.to)}</span>
              <span className="text-[13px] text-muted">{event.by} · {formatDate(event.at)}</span>
            </li>)}
          </ol>
        </div>
      </Card>}
    </Page>
  );
};
