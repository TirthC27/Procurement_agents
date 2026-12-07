import { Download, FileText } from 'lucide-react';
import { Button, DASH, KeyValue, Modal } from '../ui';

interface DocumentViewerModalProps {
  isOpen: boolean;
  tender: any;
  onClose: () => void;
}

const closingDate = (value?: string) => {
  if (!value) return DASH;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString();
};

export function DocumentViewerModal({ isOpen, tender, onClose }: DocumentViewerModalProps) {
  if (!isOpen || !tender) return null;

  const handleDownload = () => {
    // Download PDF from server
    const tenderId = tender.id || tender.tender_id || tender.tender_number;
    const link = document.createElement('a');
    link.href = `/tenders/${tenderId}/pdf`;
    link.download = `${tender.tender_number}.pdf`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  return (
    <Modal
      open={isOpen}
      onClose={onClose}
      width="max-w-3xl"
      title={tender.title}
      description={tender.organization_name}
      footer={<>
        <Button onClick={onClose}>Close</Button>
        <Button variant="primary" icon={<Download className="h-4 w-4" />} onClick={handleDownload}>Download PDF</Button>
      </>}
    >
      <div className="flex flex-col items-center justify-center rounded-card border border-hairline bg-subtle px-6 py-10 text-center">
        <span className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl border-[1.5px] border-line bg-surface text-ink">
          <FileText className="h-5 w-5" />
        </span>
        <p className="text-[15px] font-bold text-ink">PDF Document</p>
        <p className="mt-1 text-[13px] text-muted">Tender Number: <span className="font-semibold text-ink">{tender.tender_number}</span></p>
        <p className="mt-1 text-[13px] text-muted">Use Download PDF to view the complete document.</p>
      </div>

      <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-4">
        <KeyValue label="Value" value={tender.value ? `₹ ${parseFloat(tender.value).toLocaleString('en-IN')}` : DASH} />
        <KeyValue label="Closing date" value={closingDate(tender.bidding_closing_date)} />
        <KeyValue label="Category" value={tender.category || DASH} />
        <KeyValue label="Source" value={tender.source || DASH} />
      </dl>

      {tender.description && (
        <div className="mt-6">
          <h3 className="bt-h3">Description</h3>
          <p className="mt-1.5 text-sm leading-relaxed text-ink">{tender.description}</p>
        </div>
      )}
    </Modal>
  );
}
