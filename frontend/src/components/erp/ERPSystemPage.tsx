import { useCallback, useEffect, useState } from 'react';
import { Award, CheckCircle, ClipboardList, PackageCheck, ReceiptText, RefreshCw } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import apiService from '../../services/api';
import { useAuth } from '../../contexts/AuthContext';
import { formatDate, formatPaise } from '../../services/http';

interface PurchaseOrder {
  po_id: string; run_id: string; scenario: string; supplier_id: string; supplier_name: string;
  tender_id: string | null; submission_id: string | null; award_id: string | null; total_paise: number;
  approved_by: string | null; issued_at: string; status: string; void_reason: string | null;
  history: { from: string; to: string; by: string; at: string }[];
}

const nextAction: Record<string, string> = {
  issued: 'Record supplier acknowledgement', acknowledged: 'Record goods receipt', goods_received: 'Match invoice',
};
const statusColor: Record<string, string> = {
  issued: 'bg-blue-100 text-blue-800', acknowledged: 'bg-yellow-100 text-yellow-800',
  goods_received: 'bg-teal-100 text-teal-800', invoice_matched: 'bg-green-100 text-green-800', voided: 'bg-gray-200 text-gray-700',
};

/** Simulated ERP ledger for the purchase orders issued by the human approval workflow. */
export const ERPSystemPage = () => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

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
  const stats = [
    { title: 'Simulated purchase orders', value: active.length, icon: ReceiptText, border: 'border-[#06AEA9]' },
    { title: 'Final tender awards', value: active.filter(order => order.award_id).length, icon: Award, border: 'border-blue-500' },
    { title: 'Goods received', value: active.filter(order => ['goods_received', 'invoice_matched'].includes(order.status)).length, icon: PackageCheck, border: 'border-green-500' },
    { title: 'Committed value (simulated)', value: formatPaise(active.reduce((sum, order) => sum + order.total_paise, 0)), icon: ClipboardList, border: 'border-purple-500' },
  ];

  return (
    <div className="min-h-screen bg-gray-50">
      <div className="bg-gradient-to-r from-[#06AEA9] to-[#028090] text-white px-8 py-4 shadow-lg">
        <div className="max-w-7xl mx-auto flex items-center justify-between">
          <div>
            <h1 className="text-3xl font-bold mb-2">ERP System</h1>
            <p className="text-white/90">Mock ERP ledger for purchase orders approved in BidTrust. No real order, payment or message is sent.</p>
          </div>
          <button onClick={load} className="flex items-center gap-2 px-4 py-2 bg-white/10 hover:bg-white/20 text-white rounded-lg border border-white/20">
            <RefreshCw className="w-5 h-5" /> Refresh
          </button>
        </div>
      </div>

      <div className="max-w-7xl mx-auto px-8 py-6">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-6 mb-6">
          {stats.map(item => <div key={item.title} className={`bg-white rounded-lg shadow-md p-6 border-l-4 ${item.border}`}>
            <div className="flex items-center justify-between mb-2"><p className="text-gray-600 text-sm">{item.title}</p><item.icon className="w-5 h-5 text-[#06AEA9]" /></div>
            <p className="text-2xl font-bold text-gray-900">{item.value}</p>
          </div>)}
        </div>
        {error && <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}
        <div className="bg-white rounded-lg shadow-md overflow-hidden">
          <div className="p-6 border-b border-gray-200">
            <h2 className="text-xl font-bold text-gray-900 flex items-center gap-2"><ReceiptText className="w-6 h-6 text-[#06AEA9]" /> Purchase orders ({orders.length})</h2>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50"><tr>
                {['PO', 'Supplier', 'Tender / award', 'Amount', 'Approved', 'Status', 'ERP action'].map(title =>
                  <th key={title} className="text-left py-4 px-6 font-semibold text-gray-900 uppercase text-xs tracking-wider">{title}</th>)}
              </tr></thead>
              <tbody className="divide-y divide-gray-200">
                {orders.map(order => <tr key={order.po_id} className="hover:bg-gray-50 align-top">
                  <td className="py-4 px-6"><span className="inline-flex px-2.5 py-1 rounded-full text-xs font-medium bg-[#06AEA9]/10 text-[#06AEA9]">{order.po_id}</span>
                    <p className="mt-1 text-xs text-gray-500">{order.scenario?.replace(/[_-]/g, ' ')}</p></td>
                  <td className="py-4 px-6"><button className="font-medium text-gray-900 hover:underline" onClick={() => navigate(`/vendor/${order.supplier_id}`)}>{order.supplier_name}</button>
                    <p className="text-xs text-gray-500">{order.supplier_id}</p></td>
                  <td className="py-4 px-6 text-gray-700">{order.tender_id || '—'}{order.award_id && <p className="text-xs text-teal-800">{order.award_id} · {order.submission_id}</p>}</td>
                  <td className="py-4 px-6 font-semibold">{formatPaise(order.total_paise)}</td>
                  <td className="py-4 px-6 text-gray-600">{order.approved_by || '—'}<p className="text-xs">{formatDate(order.issued_at)}</p></td>
                  <td className="py-4 px-6"><span className={`inline-flex px-3 py-1 rounded-full text-xs font-medium ${statusColor[order.status] || 'bg-gray-100'}`}>{order.status.replace(/_/g, ' ')}</span>
                    {order.void_reason && <p className="mt-1 max-w-xs text-xs text-gray-500">{order.void_reason}</p>}
                    {order.history.slice(-1).map(event => <p key={event.at} className="mt-1 text-xs text-gray-500">{event.by} · {formatDate(event.at)}</p>)}</td>
                  <td className="py-4 px-6">{nextAction[order.status]
                    ? <button disabled={busy === order.po_id} onClick={() => void advance(order)}
                      className="px-3 py-1.5 bg-[#06AEA9] text-white rounded-lg hover:bg-[#028090] text-xs disabled:opacity-50">{nextAction[order.status]}</button>
                    : order.status === 'invoice_matched' ? <span className="flex items-center gap-1 text-green-700 text-xs"><CheckCircle className="w-4 h-4" /> Closed</span> : null}</td>
                </tr>)}
                {!loading && orders.length === 0 && <tr><td colSpan={7} className="py-12 text-center text-gray-500">
                  <ReceiptText className="w-12 h-12 mx-auto mb-3 text-gray-400" />
                  <p className="text-lg font-medium">No simulated purchase orders yet</p>
                  <p className="text-sm mt-1">Approve an eligible quotation in Hackathon Demo, Procure OS or a tender Award Decision.</p>
                </td></tr>}
                {loading && <tr><td colSpan={7} className="py-8 text-center text-gray-500">Loading…</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
