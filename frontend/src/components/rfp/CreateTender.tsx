import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { FileOutput, FileText, Plus, Trash2 } from 'lucide-react';
import apiService from '../../services/api';
import { Button, Card, CardHeader, DASH, EmptyState, Input, Notice, Page, PageHeader, Select, TableFrame, parseRupeeInput } from '../ui';
import { BackToTenders, TenderBasicSection, TenderFormActions, TenderToast, TenderToastState, ceilingFromForm } from './TenderFormParts';

interface TenderFormData {
  title: string;
  estimatedValue: string;
  earnestMoneyDeposit: string;
  closingDate: string;
  description: string;
  budgetCeiling: string;
  budgetIncludesGst: '' | 'incl' | 'excl';
  publishStatus: 'draft' | 'public';
  attachment: File | null;
  items: { sku: string; quantity: string }[];
}
type CatalogueItem = { sku: string; name: string; unit: string };

const MAX_LINE_ITEMS = 8;

const formatFileSize = (bytes: number) =>
  bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;

export default function CreateTender() {
  const navigate = useNavigate();
  const [formData, setFormData] = useState<TenderFormData>({
    title: '',
    estimatedValue: '',
    earnestMoneyDeposit: '',
    closingDate: '',
    description: '',
    budgetCeiling: '',
    budgetIncludesGst: '',
    publishStatus: 'draft',
    attachment: null,
    items: []
  });
  const [catalogue, setCatalogue] = useState<CatalogueItem[]>([]);
  useEffect(() => {
    apiService.getProcurementMetadata().then((value: { catalogue: CatalogueItem[] }) => setCatalogue(value.catalogue || []))
      .catch(() => setCatalogue([]));
  }, []);
  const [toast, setToast] = useState<TenderToastState | null>(null);
  const [quantityConfirmed, setQuantityConfirmed] = useState(false);

  const handleInputChange = (field: keyof TenderFormData, value: any) => {
    if (field === 'items' || field === 'description') setQuantityConfirmed(false);
    setFormData(prev => ({ ...prev, [field]: value }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      // A blank amount is stored as null (unknown), never as an invented 0; unparseable text is rejected.
      const amount = parseRupeeInput(formData.estimatedValue);
      const emd = parseRupeeInput(formData.earnestMoneyDeposit);
      if (Number.isNaN(amount) || Number.isNaN(emd) || (amount ?? 0) < 0 || (emd ?? 0) < 0) {
        setToast({ message: 'Enter amounts in rupees, for example 15000, ₹45,00,000 or 1.5 lakh.', type: 'error' });
        return;
      }
      const budget = ceilingFromForm(formData, parseRupeeInput);
      if ('error' in budget) { setToast({ message: budget.error, type: 'error' }); return; }
      if (quantityWarnings.length && !quantityConfirmed) {
        setQuantityConfirmed(true);
        setToast({ message: `${quantityWarnings[0]} Check the quantity, then select Create Tender again to keep it.`, type: 'error' });
        return;
      }

      const tenderData = {
        title: formData.title,
        description: formData.description,
        amount: amount,
        earnest_money_deposit: emd,
        budget_ceiling: budget.ceiling,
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

  const unitFor = (sku: string) => catalogue.find(product => product.sku === sku)?.unit || DASH;
  const atItemLimit = formData.items.length >= MAX_LINE_ITEMS;
  // TND-2026-144: the line item said 60 while the description said 100 metres, so every quotation was held.
  const describedQuantities = [...formData.description.matchAll(/(\d[\d,]*(?:\.\d+)?)\s*(?:metres?|meters?|mtrs?|m\b|pieces?|pcs|nos|units?)/gi)]
    .map(match => Number(match[1].replace(/,/g, '')));
  const quantityWarnings = describedQuantities.length ? formData.items
    .map((item, index) => ({ item, index }))
    .filter(({ item }) => item.sku && Number(item.quantity) > 0 && !describedQuantities.includes(Number(item.quantity)))
    .map(({ item, index }) => `Line item ${index + 1} (${item.sku}) is ${item.quantity}, but the description mentions ${describedQuantities.join(', ')}.`) : [];

  return (
    <Page>
      <PageHeader
        eyebrow={<BackToTenders onClick={() => navigate('/tender-manager')} />}
        title="Create New Tender"
        description="Add a new tender to the system"
        actions={<Button type="button" variant="secondary" onClick={fillDemoData}>Fill Demo Data</Button>}
      />

      <form onSubmit={handleSubmit} className="mx-auto max-w-[880px] space-y-6">
        <TenderBasicSection values={formData} onChange={handleInputChange}
          titlePlaceholder="e.g., Supply of 4 sq mm FRLS copper wire" />

        {/* Catalogue requirements */}
        <Card strong as="section" className="p-6">
          <CardHeader
            title="Catalogue requirements"
            description="Optional. Quotes are checked against these items. If you leave them empty, BidTrust derives them from the indexed tender PDF when a supplier is evaluated."
          />
          <div className="mt-5 overflow-hidden rounded-xl border border-hairline">
            {formData.items.length === 0 ? (
              <EmptyState className="py-8" title="No line items yet" description={`Add up to ${MAX_LINE_ITEMS} items from the catalogue.`} />
            ) : (
              <TableFrame>
                <table className="bt-table w-full min-w-[560px]">
                  <thead>
                    <tr>
                      <th className="w-10">#</th>
                      <th>Catalogue item</th>
                      <th className="w-36">Quantity</th>
                      <th className="w-20">Unit</th>
                      <th className="w-24"><span className="sr-only">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {formData.items.map((item, index) => (
                      <tr key={index}>
                        <td className="text-muted bt-num">{index + 1}</td>
                        <td>
                          <Select aria-label={`Catalogue item ${index + 1}`} value={item.sku}
                            onChange={e => handleInputChange('items', formData.items.map((row, i) => i === index ? { ...row, sku: e.target.value } : row))}>
                            <option value="">Select a catalogue item</option>
                            {catalogue.map(product => <option key={product.sku} value={product.sku}>{product.sku} · {product.name} ({product.unit})</option>)}
                          </Select>
                        </td>
                        <td>
                          <Input type="number" min="1" className="bt-num" placeholder="Quantity" aria-label={`Quantity ${index + 1}`} value={item.quantity}
                            onChange={e => handleInputChange('items', formData.items.map((row, i) => i === index ? { ...row, quantity: e.target.value } : row))} />
                        </td>
                        <td className="text-muted">{item.sku ? unitFor(item.sku) : DASH}</td>
                        <td className="text-right">
                          <Button type="button" variant="ghost" size="sm" className="text-danger" icon={<Trash2 className="h-4 w-4" aria-hidden />}
                            onClick={() => handleInputChange('items', formData.items.filter((_, i) => i !== index))}>Remove</Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableFrame>
            )}
          </div>
          {quantityWarnings.length > 0 && (
            <Notice tone="warning" className="mt-4" data-testid="quantity-mismatch-warning">
              {quantityWarnings.join(' ')} Supplier quotations are checked against the line-item quantity, so a mismatch holds every quotation.
            </Notice>
          )}
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <Button type="button" variant="secondary" size="sm" icon={<Plus className="h-4 w-4" aria-hidden />} disabled={atItemLimit}
              onClick={() => handleInputChange('items', [...formData.items, { sku: '', quantity: '' }])}>Add line item</Button>
            <span className="text-xs text-muted bt-num">{formData.items.length} of {MAX_LINE_ITEMS} line items</span>
          </div>
        </Card>

        {/* Tender documents */}
        <Card strong as="section" className="p-6">
          <CardHeader title="Tender documents" description="Optional. One file, uploaded after the tender is created." />
          <div className="mt-5 rounded-card border-[1.5px] border-dashed border-line bg-canvas px-6 py-8 text-center">
            <span className="mx-auto flex h-11 w-11 items-center justify-center rounded-xl border-[1.5px] border-line bg-surface text-ink">
              <FileOutput className="h-5 w-5" aria-hidden />
            </span>
            <div className="mt-3">
              <label htmlFor="file-upload" className="bt-btn bt-btn-secondary bt-btn-sm cursor-pointer focus-within:ring-2 focus-within:ring-accent">
                <span>{formData.attachment ? 'Replace file' : 'Upload a file'}</span>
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
            </div>
            <p className="mt-3 text-[13px] text-muted">PDF (indexed, up to 24 MiB and 250 pages), DOCX, XLSX, CSV or images</p>
          </div>
          {formData.attachment && (
            <div className="mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-hairline bg-surface px-4 py-3">
              <FileText className="h-4 w-4 flex-shrink-0 text-muted" aria-hidden />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-semibold text-ink">Selected: {formData.attachment.name}</p>
                <p className="text-xs text-muted bt-num">{formatFileSize(formData.attachment.size)} · Not uploaded yet. It uploads when you create the tender.</p>
              </div>
            </div>
          )}
          {!formData.attachment && (
            <Notice tone="info" className="mt-4">No file selected.</Notice>
          )}
        </Card>

        <TenderFormActions onCancel={() => navigate('/tender-manager')} submitLabel="Create Tender"
          note="New tenders are saved as drafts." />
      </form>

      {toast && <TenderToast toast={toast} onClose={() => setToast(null)} />}
    </Page>
  );
}
