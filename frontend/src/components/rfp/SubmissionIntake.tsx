import { useEffect, useState } from 'react';
import { Upload } from 'lucide-react';
import apiService from '../../services/api';

type Supplier = { id: string; name: string; language: string };

/**
 * Simulated supplier-portal intake: creates a submission linked to a register supplier and uploads the
 * quotation, which starts the shared SIE evaluation against this tender.
 */
export default function SubmissionIntake({ tenderId, awarded, onCreated }: {
  tenderId: string; awarded: boolean; onCreated: (bidId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [supplierId, setSupplierId] = useState('');
  const [otherName, setOtherName] = useState('');
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [limits, setLimits] = useState<{ max_file_mib: number; max_pages: number } | null>(null);

  useEffect(() => {
    if (!open || limits) return;
    apiService.getProcurementMetadata().then((value: { limits?: { max_file_mib: number; max_pages: number } }) =>
      setLimits(value.limits || null)).catch(() => undefined);
  }, [open, limits]);

  useEffect(() => {
    if (!open || suppliers.length) return;
    apiService.getVendors().then((value: { vendors: Supplier[] }) => {
      setSuppliers(value.vendors);
      setSupplierId(value.vendors[0]?.id || '');
    }).catch((failure: Error) => setError(failure.message));
  }, [open, suppliers.length]);

  const supplier = suppliers.find(item => item.id === supplierId);
  const bidder = supplierId === 'other' ? otherName.trim() : supplier?.name || '';

  async function submit() {
    if (!bidder || !file) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const created = await apiService.createSubmission(tenderId, {
        bidder_name: bidder, bidder_contact: 'Synthetic contact', bidder_phone: '0000000000',
        bidder_email: 'supplier@example.invalid', bid_amount: 0,
        ...(supplier ? { supplier_id: supplier.id, language: supplier.language } : {}),
      });
      const uploaded = await apiService.addSubmissionAttachment(created.bid_id, file);
      if (uploaded.evaluation_error) throw new Error(`Submission ${created.bid_id} saved, but evaluation did not start: ${uploaded.evaluation_error}`);
      setNotice(created.registered ? 'Submission saved. SIE evaluation started.' : 'Submission saved. The bidder is not in the register, so the evaluation will hold it.');
      setFile(undefined);
      onCreated(created.bid_id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The submission could not be saved.');
    } finally { setBusy(false); }
  }

  if (awarded) return null;
  return <div className="mt-3 rounded-xl border border-dashed border-gray-300 p-3 text-xs">
    {!open ? <button className="flex items-center gap-1 font-semibold text-[#028090]" onClick={() => setOpen(true)}>
      <Upload className="w-3.5 h-3.5" /> Add supplier submission
    </button> : <div className="space-y-2">
      <p className="font-semibold text-gray-800">Simulated supplier portal</p>
      <select aria-label="Supplier" className="w-full rounded border p-1.5" value={supplierId} onChange={e => setSupplierId(e.target.value)}>
        {suppliers.map(item => <option key={item.id} value={item.id}>{item.name} ({item.id})</option>)}
        <option value="other">Bidder not in the register…</option>
      </select>
      {supplierId === 'other' && <input className="w-full rounded border p-1.5" placeholder="Bidder name" value={otherName} onChange={e => setOtherName(e.target.value)} />}
      <input type="file" accept="application/pdf,image/png,image/jpeg,.pdf,.png,.jpg,.jpeg" onChange={e => setFile(e.target.files?.[0])} />
      <p className="text-gray-500">{limits
        ? `PDF, PNG or JPEG quotation up to ${limits.max_file_mib} MiB. PDFs up to ${limits.max_pages} pages; scanned pages are read with SIE OCR.`
        : 'PDF, PNG or JPEG quotation.'}</p>
      <div className="flex gap-2">
        <button className="rounded bg-[#06AEA9] px-3 py-1.5 font-semibold text-white disabled:opacity-50" disabled={busy || !bidder || !file} onClick={() => void submit()}>
          {busy ? 'Uploading…' : 'Submit and evaluate'}</button>
        <button className="rounded border px-3 py-1.5" onClick={() => setOpen(false)}>Close</button>
      </div>
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {notice && <p className="text-teal-800">{notice}</p>}
    </div>}
  </div>;
}
