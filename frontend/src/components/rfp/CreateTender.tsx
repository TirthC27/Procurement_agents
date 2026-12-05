import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowLeft, Save, FileText, FileOutput } from 'lucide-react';
import apiService from '../../services/api';
import SimpleToast from '../common/SimpleToast';

interface TenderFormData {
  title: string;
  estimatedValue: string;
  earnestMoneyDeposit: string;
  closingDate: string;
  description: string;
  publishStatus: 'draft' | 'public';
  attachment: File | null;
  items: { sku: string; quantity: string }[];
}
type CatalogueItem = { sku: string; name: string; unit: string };

export default function CreateTender() {
  const navigate = useNavigate();
  const [formData, setFormData] = useState<TenderFormData>({
    title: '',
    estimatedValue: '',
    earnestMoneyDeposit: '',
    closingDate: '',
    description: '',
    publishStatus: 'draft',
    attachment: null,
    items: []
  });
  const [catalogue, setCatalogue] = useState<CatalogueItem[]>([]);
  useEffect(() => {
    apiService.getProcurementMetadata().then((value: { catalogue: CatalogueItem[] }) => setCatalogue(value.catalogue || []))
      .catch(() => setCatalogue([]));
  }, []);
  const [toast, setToast] = useState<{ message: string; type: 'success' | 'error' | 'info' } | null>(null);

  const handleInputChange = (field: keyof TenderFormData, value: any) => {
    setFormData(prev => ({ ...prev, [field]: value }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const amount = parseFloat(formData.estimatedValue.replace(/[₹,\s]/g, '')) || 0;
      const emd = parseFloat(formData.earnestMoneyDeposit.replace(/[₹,\s]/g, '')) || 0;
      
      const tenderData = {
        title: formData.title,
        description: formData.description,
        amount: amount,
        earnest_money_deposit: emd,
        end_date: new Date(formData.closingDate).toISOString(),
        stage: formData.publishStatus === 'public' ? 'live' : 'draft',
        ...(formData.items.length ? { items: formData.items
          .filter(item => item.sku && Number(item.quantity) > 0)
          .map(item => ({ sku: item.sku, quantity: Number(item.quantity) })) } : {}),
      };
      
      const response = await apiService.createTender(tenderData);
      let message = `Tender ${response.tender_id} created.`;
      if (response && response.tender_id && formData.attachment) {
        try {
          const uploaded = await apiService.addTenderAttachment(response.tender_id, formData.attachment);
          message += uploaded.indexing_error ? ` The PDF was attached but not indexed: ${uploaded.indexing_error}`
            : uploaded.document_id ? ' Its PDF is being indexed with Superlinked SIE.' : ' The attachment was saved.';
        } catch (error) {
          setToast({ message: `Tender ${response.tender_id} created, but the attachment failed: ${(error as Error).message}`, type: 'error' });
          return;
        }
      }

      setToast({ message, type: 'success' });
      
      setTimeout(() => {
        navigate('/tender-manager');
      }, 1500);
    } catch (error) {
      console.error('Failed to create tender:', error);
      setToast({ message: `Failed to create tender: ${(error as Error).message || 'please try again.'}`, type: 'error' });
    }
  };

  // Synthetic tenders whose line items are in the shared demo catalogue, so supplier quotes can be evaluated end to end.
  const sampleTenders = [
    { title: 'Supply of 4 sq mm FRLS copper wire for depot rewiring', estimatedValue: '15000', earnestMoneyDeposit: '300',
      description: 'Supply 100 metres of 4 sq mm FRLS copper wire. Delivery within 14 days. Payment net 30 days.',
      items: [{ sku: 'CBL-4-FRLS', quantity: '100' }] },
    { title: 'Supply of 20 mm PPR potable water pipe for pump house', estimatedValue: '4000', earnestMoneyDeposit: '100',
      description: 'Supply 50 metres of 20 mm PPR potable water pipe. Delivery within 14 days.',
      items: [{ sku: 'PPR-20', quantity: '50' }] },
    { title: 'Supply of 18 W LED batten lights for station retrofit', estimatedValue: '30000', earnestMoneyDeposit: '600',
      description: 'Supply 60 pieces of 18 W LED batten lights. Delivery within 14 days.',
      items: [{ sku: 'LED-18', quantity: '60' }] },
  ];

  const fillDemoData = () => {
    const today = new Date();
    const nextMonth = new Date(today);
    nextMonth.setMonth(nextMonth.getMonth() + 1);
    
    // Pick random tender data
    const randomTender = sampleTenders[Math.floor(Math.random() * sampleTenders.length)];
    
    setFormData({
      ...formData,
      title: randomTender.title,
      estimatedValue: randomTender.estimatedValue,
      earnestMoneyDeposit: randomTender.earnestMoneyDeposit,
      closingDate: nextMonth.toISOString().split('T')[0],
      description: randomTender.description,
      publishStatus: 'draft',
      items: randomTender.items
    });
  };

  return (
    <div className="min-h-screen bg-gray-50">
      {/* Header */}
      <div className="bg-gradient-to-r from-[#06AEA9] to-[#028090] text-white px-8 py-4 shadow-lg">
        <div className="max-w-7xl mx-auto">
          <div className="flex items-center gap-4">
            <button
              onClick={() => navigate('/tender-manager')}
              className="p-2 hover:bg-white/10 rounded-lg transition-colors"
            >
              <ArrowLeft className="w-5 h-5" />
            </button>
            <div className="flex-1">
              <h1 className="text-3xl font-bold mb-2">Create New Tender</h1>
              <p className="text-white/90">Add a new tender to the system</p>
            </div>
            <button
              type="button"
              onClick={fillDemoData}
              className="px-6 py-3 bg-white/10 hover:bg-white/20 text-white rounded-lg transition-colors border border-white/20 font-semibold"
            >
              Fill Demo Data
            </button>
          </div>
        </div>
      </div>

      {/* Form Content */}
      <div className="max-w-4xl mx-auto px-8 py-6">
        <form onSubmit={handleSubmit} className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          {/* Basic Information */}
          <div className="mb-6">
            <h2 className="text-xl font-bold text-gray-900 mb-4 flex items-center gap-2">
              <FileText className="w-5 h-5 text-[#06AEA9]" />
              Basic Information
            </h2>
            
            <div className="grid grid-cols-2 gap-4">
              <div className="col-span-2">
                <label className="block text-sm font-medium text-gray-700 mb-2">
                  Tender Title <span className="text-red-500">*</span>
                </label>
                <input
                  type="text"
                  value={formData.title}
                  onChange={(e) => handleInputChange('title', e.target.value)}
                  placeholder="e.g., Supply of 4 sq mm FRLS copper wire"
                  className="w-full px-4 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-[#06AEA9]"
                  required
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">
                  Estimated Value <span className="text-red-500">*</span>
                </label>
                <input
                  type="text"
                  value={formData.estimatedValue}
                  onChange={(e) => handleInputChange('estimatedValue', e.target.value)}
                  placeholder="₹ 45,00,000"
                  className="w-full px-4 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-[#06AEA9]"
                  required
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">
                  Earnest Money Deposit (EMD) <span className="text-red-500">*</span>
                </label>
                <input
                  type="text"
                  value={formData.earnestMoneyDeposit}
                  onChange={(e) => handleInputChange('earnestMoneyDeposit', e.target.value)}
                  placeholder="₹ 50,000"
                  className="w-full px-4 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-[#06AEA9]"
                  required
                />
              </div>

              <div className="col-span-2">
                <label className="block text-sm font-medium text-gray-700 mb-2">
                  Closing Date <span className="text-red-500">*</span>
                </label>
                <input
                  type="date"
                  value={formData.closingDate}
                  onChange={(e) => handleInputChange('closingDate', e.target.value)}
                  className="w-full px-4 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-[#06AEA9]"
                  required
                />
              </div>

              <div className="col-span-2">
                <label className="block text-sm font-medium text-gray-700 mb-2">
                  Description
                </label>
                <textarea
                  value={formData.description}
                  onChange={(e) => handleInputChange('description', e.target.value)}
                  placeholder="Enter detailed description of the tender requirements..."
                  rows={4}
                  className="w-full px-4 py-2 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-[#06AEA9]"
                />
              </div>
              <div className="col-span-2">
                <label className="block text-sm font-medium text-gray-700 mb-2">Catalogue line items (optional)</label>
                <p className="text-xs text-gray-500 mb-2">Quotes are checked against these items. If you leave them empty, BidTrust derives them from the indexed tender PDF when a supplier is evaluated.</p>
                {formData.items.map((item, index) => <div key={index} className="flex gap-2 mb-2">
                  <select className="flex-1 px-3 py-2 border border-gray-300 rounded-lg" value={item.sku}
                    onChange={e => handleInputChange('items', formData.items.map((row, i) => i === index ? { ...row, sku: e.target.value } : row))}>
                    <option value="">Select a catalogue item</option>
                    {catalogue.map(product => <option key={product.sku} value={product.sku}>{product.sku} · {product.name} ({product.unit})</option>)}
                  </select>
                  <input type="number" min="1" className="w-32 px-3 py-2 border border-gray-300 rounded-lg" placeholder="Quantity" value={item.quantity}
                    onChange={e => handleInputChange('items', formData.items.map((row, i) => i === index ? { ...row, quantity: e.target.value } : row))} />
                  <button type="button" className="px-3 text-red-600" onClick={() => handleInputChange('items', formData.items.filter((_, i) => i !== index))}>Remove</button>
                </div>)}
                <button type="button" className="text-sm text-[#06AEA9] underline" disabled={formData.items.length >= 8}
                  onClick={() => handleInputChange('items', [...formData.items, { sku: '', quantity: '' }])}>Add line item</button>
              </div>
              <div className="col-span-2">
                <label className="block text-sm font-medium text-gray-700 mb-2">
                  Tender Documents (Optional)
                </label>
                <div className="mt-1 flex justify-center px-6 pt-5 pb-6 border-2 border-gray-300 border-dashed rounded-lg hover:border-[#06AEA9] transition-colors">
                  <div className="space-y-1 text-center">
                    <FileOutput className="mx-auto h-12 w-12 text-gray-400" />
                    <div className="flex text-sm text-gray-600">
                      <label
                        htmlFor="file-upload"
                        className="relative cursor-pointer bg-white rounded-md font-medium text-[#06AEA9] hover:text-[#028090] focus-within:outline-none focus-within:ring-2 focus-within:ring-offset-2 focus-within:ring-[#06AEA9]"
                      >
                        <span>Upload a file</span>
                        <input
                          id="file-upload"
                          name="file-upload"
                          type="file"
                          className="sr-only"
                          onChange={(e) => {
                            if (e.target.files && e.target.files[0]) {
                              handleInputChange('attachment', e.target.files[0]);
                            }
                          }}
                        />
                      </label>
                      <p className="pl-1">or drag and drop</p>
                    </div>
                    <p className="text-xs text-gray-500">
                      PDF (indexed, up to 24 MiB and 250 pages), DOCX, XLSX, CSV or images
                    </p>
                    {formData.attachment && (
                      <p className="text-sm text-[#06AEA9] font-medium mt-2">
                        Selected: {formData.attachment.name}
                      </p>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Action Buttons */}
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-gray-200">
            <button
              type="button"
              onClick={() => navigate('/tender-manager')}
              className="px-6 py-2 border border-gray-300 text-gray-700 rounded-lg hover:bg-gray-50 transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="px-6 py-2 bg-[#06AEA9] text-white rounded-lg hover:bg-[#028090] transition-colors flex items-center gap-2"
            >
              <Save className="w-4 h-4" />
              Create Tender
            </button>
          </div>
        </form>
      </div>

      {/* Toast Notification */}
      {toast && (
        <SimpleToast
          message={toast.message}
          type={toast.type}
          onClose={() => setToast(null)}
        />
      )}
    </div>
  );
}
