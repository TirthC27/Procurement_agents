import { useEffect, useRef, useState } from 'react';
import { FileUp, MessageSquare, Plus } from 'lucide-react';
import apiService from '../../services/api';
import { Button, Field, Input, Modal, Notice, Segmented, Select, Textarea } from '../ui';
import { isSpreadsheet, SpreadsheetFilePreview } from './detail/SpreadsheetEvidence';
type Supplier = { id: string; name: string; language: string };

const formatSize = (bytes: number) => bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MiB` : `${Math.max(1, Math.round(bytes / 1024))} KiB`;

/**
 * Simulated supplier-portal intake: creates a submission linked to a register supplier and uploads the
 * quotation, which starts the shared SIE evaluation against this tender.
 */
export default function SubmissionIntake({ tenderId, awarded, onCreated, compact }: {
  tenderId: string; awarded: boolean; onCreated: (bidId: string) => void; compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [supplierId, setSupplierId] = useState('');
  const [otherName, setOtherName] = useState('');
  const [file, setFile] = useState<File>();
  const [source, setSource] = useState<'file' | 'message'>('file');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [limits, setLimits] = useState<{ max_file_mib: number; max_pages: number } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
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
  const ready = source === 'file' ? !!file : message.trim().length > 0;
  async function submit() {
    if (!bidder || !ready) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      setPhase('Saving submission…');
      const created = await apiService.createSubmission(tenderId, {
        bidder_name: bidder, bidder_contact: 'Synthetic contact', bidder_phone: '0000000000',
        bidder_email: 'supplier@example.invalid', bid_amount: 0,
        ...(supplier ? { supplier_id: supplier.id, language: supplier.language } : {}),
      });
      setPhase('Uploading quotation…');
      const uploaded = source === 'file' && file ? await apiService.addSubmissionAttachment(created.bid_id, file)
        : await apiService.addSubmissionMessage(created.bid_id, message.trim());
      setMessage('');
      if (uploaded.evaluation_error) throw new Error(`Submission ${created.bid_id} saved, but evaluation did not start: ${uploaded.evaluation_error}`);
      setNotice(created.registered ? 'Submission saved. SIE evaluation started.' : 'Submission saved. The bidder is not in the register, so the evaluation will hold it.');
      setFile(undefined);
      if (fileInput.current) fileInput.current.value = '';
      onCreated(created.bid_id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The submission could not be saved.');
    } finally { setBusy(false); setPhase(''); }
  }
  if (awarded) return null;
  return <>
    <Button variant={compact ? 'secondary' : 'primary'} size="sm" icon={<Plus className="h-4 w-4" />} onClick={() => setOpen(true)} className="w-full">
      Add supplier submission
    </Button>
    <Modal open={open} onClose={() => setOpen(false)} side width="max-w-md" title="Simulated supplier portal"
      description={`Submit a supplier quotation for ${tenderId}. Evaluation starts as soon as the file is uploaded.`}
      footer={<>
        <Button variant="ghost" onClick={() => setOpen(false)}>Close</Button>
        <Button variant="primary" loading={busy} disabled={!bidder || !ready} onClick={() => void submit()}>
          {busy ? phase || 'Uploading…' : 'Submit and evaluate'}</Button>
      </>}>
      <div className="space-y-5">
        <Field label="Registered supplier" htmlFor="intake-supplier">
          <Select id="intake-supplier" aria-label="Supplier" value={supplierId} onChange={e => setSupplierId(e.target.value)} disabled={busy}>
            {suppliers.map(item => <option key={item.id} value={item.id}>{item.name} ({item.id})</option>)}
            <option value="other">Bidder not in the register…</option>
          </Select>
        </Field>
        {supplierId === 'other' && <Field label="Bidder name" htmlFor="intake-other" hint="Unregistered bidders are held by policy.">
          <Input id="intake-other" placeholder="Bidder name" value={otherName} onChange={e => setOtherName(e.target.value)} disabled={busy} />
        </Field>}
        <Segmented ariaLabel="Quotation source" value={source} onChange={value => setSource(value as 'file' | 'message')}
          items={[{ id: 'file', label: 'Quotation file', icon: <FileUp className="h-4 w-4" />, disabled: busy },
                  { id: 'message', label: 'WhatsApp text', icon: <MessageSquare className="h-4 w-4" />, disabled: busy }]} />
        {source === 'message' && <Field label="Supplier message" htmlFor="intake-message"
          hint="Paste the supplier's quotation message. It is evaluated with the same text extraction as the AI Lab.">
          <Textarea id="intake-message" rows={7} maxLength={9000} value={message} disabled={busy} onChange={e => setMessage(e.target.value)}
            placeholder="Narmada Budget Materials, quote Q-NARMADA-001. 100 m 4 sq mm wire, Rs 85/m plus 18% GST…" />
        </Field>}
        {source === 'file' && <div>
          <p className="bt-label">Quotation file</p>
          <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-card border-[1.5px] border-dashed border-line bg-canvas px-4 py-7 text-center transition-colors hover:bg-subtle">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl border-[1.5px] border-line bg-surface"><FileUp className="h-5 w-5" /></span>
            <span className="text-sm font-semibold text-ink">{file ? 'Replace file' : 'Choose a quotation file'}</span>
            <span className="text-xs text-muted">{limits
              ? `PDF, PNG, JPEG, XLSX, XLS or CSV quotation up to ${limits.max_file_mib} MiB. PDFs up to ${limits.max_pages} pages; scanned pages are read with SIE OCR; spreadsheets are read cell by cell.`
              : 'PDF, PNG, JPEG, XLSX, XLS or CSV quotation.'}</span>
            <input ref={fileInput} type="file" className="sr-only" disabled={busy}
              accept="application/pdf,image/png,image/jpeg,.pdf,.png,.jpg,.jpeg,.xlsx,.xls,.csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel,text/csv"
              onChange={e => setFile(e.target.files?.[0])} />
          </label>
          {file && <div className="mt-2 flex items-center justify-between gap-3 rounded-xl border border-hairline px-3 py-2 text-[13px]">
            <span className="min-w-0 truncate font-semibold text-ink">{file.name}</span>
            <span className="flex-shrink-0 text-muted bt-num">{formatSize(file.size)} · not uploaded yet</span>
          </div>}
          {file && isSpreadsheet(file.name) && <div className="mt-3"><SpreadsheetFilePreview file={file} /></div>}
        </div>}
        {busy && <Notice tone="ai" title={phase}>Keep this panel open until the upload finishes. The evaluation then continues in the background.</Notice>}
        {error && <Notice tone="error">{error}</Notice>}
        {notice && <Notice tone={notice.includes('hold') ? 'warning' : 'success'}>{notice}</Notice>}
      </div>
    </Modal>
  </>;
}
