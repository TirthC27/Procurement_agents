import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Users, Search, CheckCircle, AlertTriangle, XCircle, Eye, Download, Building2 } from 'lucide-react';
import apiService from '../../services/api';
import { formatDate } from '../../services/http';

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

  const getStatusIcon = (status: VendorStatus) => {
    if (status === 'Verified') return <CheckCircle className="w-5 h-5 text-green-600" />;
    if (status === 'Delivery risk') return <AlertTriangle className="w-5 h-5 text-orange-600" />;
    return <XCircle className="w-5 h-5 text-red-600" />;
  };
  const getStatusColor = (status: VendorStatus) => status === 'Verified'
    ? 'bg-green-100 text-green-700 border-green-300'
    : status === 'Delivery risk' ? 'bg-orange-100 text-orange-700 border-orange-300' : 'bg-red-100 text-red-700 border-red-300';
  const onTimeColor = (value: number) => value >= 90 ? 'text-green-600' : value >= 75 ? 'text-yellow-600' : 'text-red-600';

  const filteredVendors = vendors.filter(vendor =>
    vendor.name.toLowerCase().includes(searchQuery.toLowerCase()) && (filterStatus === 'all' || vendor.status === filterStatus));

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

  return (
    <div className="min-h-screen bg-white">
      <div className="bg-gradient-to-r from-[#06AEA9] to-[#028090] text-white px-8 py-6 shadow-sm">
        <div className="max-w-7xl mx-auto">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="text-2xl font-bold mb-1">Vendor Management</h1>
              <p className="text-white/90 text-sm">Synthetic supplier register used by the procurement engine · mock GST and company checks</p>
            </div>
            <button onClick={exportCsv} disabled={!filteredVendors.length}
              className="px-5 py-2.5 bg-white text-[#06AEA9] rounded-lg hover:bg-gray-50 transition-colors font-medium flex items-center gap-2 disabled:opacity-50">
              <Download className="w-4 h-4" />
              Export
            </button>
          </div>
        </div>
      </div>

      <div className="bg-white border-b border-gray-200 px-8 py-5">
        <div className="max-w-7xl mx-auto">
          <div className="flex items-center gap-4">
            <div className="flex-1 relative">
              <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 w-4 h-4 text-gray-400" />
              <input type="text" placeholder="Search vendors..." value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full pl-10 pr-4 py-2.5 border border-gray-300 rounded-lg focus:border-[#06AEA9] focus:outline-none text-sm" />
            </div>
            <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}
              className="px-4 py-2.5 border border-gray-300 rounded-lg focus:border-[#06AEA9] focus:outline-none text-sm bg-white min-w-[200px]">
              <option value="all">All Status</option>
              <option value="Verified">Verified</option>
              <option value="Delivery risk">Delivery risk</option>
              <option value="Compliance hold">Compliance hold</option>
            </select>
          </div>
        </div>
      </div>

      <div className="px-8 py-6">
        <div className="max-w-7xl mx-auto">
          {error && <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}
          <div className="bg-white rounded-lg border border-gray-200 overflow-hidden">
            <table className="w-full">
              <thead className="bg-gray-50 border-b border-gray-200">
                <tr>
                  {['Vendor', 'Language', 'Status', 'On-time', 'Quotes', 'Negotiations', 'Tenders', 'Won', 'Last Activity', 'Actions'].map(title =>
                    <th key={title} className="px-6 py-3 text-left text-xs font-semibold text-gray-700 uppercase tracking-wider">{title}</th>)}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {filteredVendors.map((vendor) => (
                  <tr key={vendor.id} className="hover:bg-gray-50 transition-colors cursor-pointer" onClick={() => navigate(`/vendor/${vendor.id}`)}>
                    <td className="px-6 py-4">
                      <div className="flex items-center gap-3">
                        <div className="w-9 h-9 rounded-lg bg-gray-100 flex items-center justify-center"><Building2 className="w-5 h-5 text-gray-600" /></div>
                        <div>
                          <p className="text-sm font-medium text-gray-900">{vendor.name}</p>
                          <p className="text-xs text-gray-500">{vendor.id}</p>
                        </div>
                      </div>
                    </td>
                    <td className="px-6 py-4 text-sm text-gray-600">{languageNames[vendor.language] || vendor.language}</td>
                    <td className="px-6 py-4">
                      <div className="flex items-center gap-2">
                        {getStatusIcon(vendor.status)}
                        <span className={`px-3 py-1 rounded-full text-xs font-semibold border ${getStatusColor(vendor.status)}`}>{vendor.status}</span>
                      </div>
                    </td>
                    <td className="px-6 py-4"><span className={`text-sm font-semibold ${onTimeColor(vendor.on_time_pct)}`}>{vendor.on_time_pct}%</span></td>
                    <td className="px-6 py-4 text-sm text-gray-900">{vendor.quotes}</td>
                    <td className="px-6 py-4 text-sm text-gray-900">{vendor.negotiations}</td>
                    <td className="px-6 py-4 text-sm text-gray-900">{vendor.tenders_participated}</td>
                    <td className="px-6 py-4"><span className="text-sm font-semibold text-green-600">{vendor.awards}</span></td>
                    <td className="px-6 py-4 text-sm text-gray-500">{formatDate(vendor.last_activity)}</td>
                    <td className="px-6 py-4">
                      <button onClick={(e) => { e.stopPropagation(); navigate(`/vendor/${vendor.id}`); }}
                        className="inline-flex items-center gap-1.5 px-4 py-2 bg-[#06AEA9] text-white rounded-lg hover:bg-[#028090] transition-colors text-sm font-medium">
                        <Eye className="w-4 h-4" />
                        View
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {loading && <p className="p-8 text-center text-sm text-gray-500">Loading the supplier register…</p>}
            {!loading && filteredVendors.length === 0 && (
              <div className="p-12 text-center">
                <Users className="w-16 h-16 text-gray-300 mx-auto mb-4" />
                <p className="text-lg font-semibold text-gray-600">No vendors found</p>
                <p className="text-sm text-gray-500 mt-1">Try adjusting your search or filters</p>
              </div>
            )}
          </div>
          <p className="mt-3 text-xs text-gray-500">Counts come from evaluated quotations, voice negotiations, tender submissions and simulated awards stored in MongoDB.</p>
        </div>
      </div>
    </div>
  );
}
