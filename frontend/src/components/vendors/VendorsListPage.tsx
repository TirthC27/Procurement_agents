import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Download, Search, Users } from 'lucide-react';
import apiService from '../../services/api';
import { formatDate } from '../../services/http';
import { Badge, Button, Card, EmptyState, Input, LoadingState, Notice, Page, PageHeader, Select, TableFrame, Tone } from '../ui';

type VendorStatus = 'Verified' | 'Delivery risk' | 'Compliance hold';
interface VendorListItem {
  id: string;
  name: string;
  language: string;
  status: VendorStatus;
  gst_verified: boolean;
  company_registered: boolean;
  on_time_pct: number;
  quotes: number;
  negotiations: number;
  tenders_participated: number;
  awards: number;
  historical_quotes: number;
  last_activity: string | null;
}

const languageNames: Record<string, string> = { en: 'English', hi: 'Hindi', hinglish: 'Hinglish' };
const statusTone: Record<VendorStatus, Tone> = { Verified: 'green', 'Delivery risk': 'yellow', 'Compliance hold': 'red' };

export default function VendorsListPage() {
  const navigate = useNavigate();
  const [searchQuery, setSearchQuery] = useState('');
  const [filterStatus, setFilterStatus] = useState<string>('all');
  const [vendors, setVendors] = useState<VendorListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    apiService.getVendors()
      .then((value: { vendors: VendorListItem[] }) => setVendors(value.vendors))
      .catch((failure: Error) => setError(failure.message || 'The supplier register is unavailable.'))
      .finally(() => setLoading(false));
  }, []);

  const query = searchQuery.trim().toLowerCase();
  const filteredVendors = vendors.filter(vendor =>
    (vendor.name.toLowerCase().includes(query) || vendor.id.toLowerCase().includes(query))
    && (filterStatus === 'all' || vendor.status === filterStatus));

  const exportCsv = () => {
    const header = ['supplier_id', 'name', 'status', 'gst_verified', 'company_registered', 'on_time_pct', 'quotes', 'negotiations', 'tenders', 'awards'];
    const rows = filteredVendors.map(v => [v.id, v.name, v.status, v.gst_verified, v.company_registered, v.on_time_pct,
      v.quotes, v.negotiations, v.tenders_participated, v.awards].map(value => `"${String(value).replace(/"/g, '""')}"`).join(','));
    const url = URL.createObjectURL(new Blob([[header.join(','), ...rows].join('\n')], { type: 'text/csv' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'bidtrust-synthetic-suppliers.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const countText = loading ? 'Loading the supplier register…'
    : `${vendors.length} supplier${vendors.length === 1 ? '' : 's'} in the synthetic register`
      + (filteredVendors.length !== vendors.length ? ` · ${filteredVendors.length} shown` : '');

  return (
    <Page>
      <PageHeader
        title="Suppliers"
        description="Synthetic supplier register used by the procurement engine. GST and company checks use mock registers."
        meta={<span>{countText}</span>}
        actions={<Button icon={<Download className="h-4 w-4" />} onClick={exportCsv} disabled={!filteredVendors.length}>Export CSV</Button>}
      />

      {error && <Notice tone="error" className="mb-4">{error}</Notice>}

      <Card strong className="overflow-hidden">
        <div className="flex flex-col gap-3 border-b border-hairline p-4 sm:flex-row sm:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" aria-hidden />
            <Input type="search" aria-label="Search suppliers" placeholder="Search by supplier name or ID" value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)} className="pl-9" />
          </div>
          <Select aria-label="Compliance status" value={filterStatus} onChange={e => setFilterStatus(e.target.value)} className="sm:w-56">
            <option value="all">All compliance statuses</option>
            <option value="Verified">Verified</option>
            <option value="Delivery risk">Delivery risk</option>
            <option value="Compliance hold">Compliance hold</option>
          </Select>
        </div>

        {loading ? <LoadingState label="Loading the supplier register…" /> : filteredVendors.length === 0 ? (
          <EmptyState icon={<Users className="h-5 w-5" />} title="No suppliers found"
            description={vendors.length ? 'Try a different search or compliance status.' : 'The supplier register returned no records.'} />
        ) : (
          <TableFrame>
            <table className="bt-table min-w-[960px]">
              <thead>
                <tr>
                  <th>Supplier</th>
                  <th>Compliance</th>
                  <th>On-time delivery</th>
                  <th className="text-right">Quotations</th>
                  <th className="text-right">Tenders</th>
                  <th className="text-right">Awards</th>
                  <th>Last activity</th>
                  <th><span className="sr-only">Action</span></th>
                </tr>
              </thead>
              <tbody>
                {filteredVendors.map(vendor => (
                  <tr key={vendor.id} className="bt-row-link" onClick={() => navigate(`/vendor/${vendor.id}`)}>
                    <td>
                      <p className="font-semibold text-ink">{vendor.name}</p>
                      <p className="text-xs text-muted">{vendor.id} · {languageNames[vendor.language] || vendor.language}</p>
                    </td>
                    <td><Badge tone={statusTone[vendor.status] || 'neutral'}>{vendor.status}</Badge></td>
                    <td className="bt-num">{vendor.on_time_pct}%</td>
                    <td className="bt-num text-right">{vendor.quotes}</td>
                    <td className="bt-num text-right">{vendor.tenders_participated}</td>
                    <td className="bt-num text-right">{vendor.awards}</td>
                    <td className="text-[13px] text-muted">{formatDate(vendor.last_activity)}</td>
                    <td className="text-right">
                      <Button size="sm" variant="ghost" onClick={e => { e.stopPropagation(); navigate(`/vendor/${vendor.id}`); }}>Open profile</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableFrame>
        )}
      </Card>
      <p className="mt-3 text-xs text-muted">Counts come from evaluated quotations, tender submissions and simulated awards stored in MongoDB. On-time delivery is the register value.</p>
    </Page>
  );
}
