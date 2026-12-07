import { useState, useEffect } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Eye, EyeOff } from 'lucide-react';
import apiService from '../../services/api';
import { Button, Card, CardHeader, Notice, Page, PageHeader, StatusBadge, cx, parseRupeeInput } from '../ui';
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
}

export default function UpdateTender() {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const [formData, setFormData] = useState<TenderFormData>({
    title: '',
    estimatedValue: '',
    earnestMoneyDeposit: '',
    closingDate: '',
    description: '',
    budgetCeiling: '',
    budgetIncludesGst: '',
    publishStatus: 'draft'
  });
  const [toast, setToast] = useState<TenderToastState | null>(null);

  // Load existing tender data based on id
  useEffect(() => {
    const fetchTender = async () => {
      if (!id) return;
      try {
        const tender = await apiService.getTenderById(id);
        setFormData({
          title: tender.title,
          estimatedValue: tender.amount != null ? String(tender.amount) : '',
          earnestMoneyDeposit: tender.earnest_money_deposit != null ? String(tender.earnest_money_deposit) : '',
          closingDate: tender.end_date ? new Date(tender.end_date).toISOString().split('T')[0] : '',
          description: tender.description,
          budgetCeiling: tender.budget_ceiling ? String(tender.budget_ceiling.amount_inr) : '',
          budgetIncludesGst: tender.budget_ceiling ? (tender.budget_ceiling.includes_gst ? 'incl' : 'excl') : '',
          publishStatus: tender.stage === 'live' ? 'public' : 'draft'
        });
      } catch (error) {
        console.error('Failed to fetch tender:', error);
        // navigate('/tender-manager');
      }
    };
    fetchTender();
  }, [id]);

  const handleInputChange = (field: keyof TenderFormData, value: string) => {
    setFormData(prev => ({ ...prev, [field]: value }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!id) return;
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

      const updateData = {
        title: formData.title,
        description: formData.description,
        amount: amount,
        earnest_money_deposit: emd,
        budget_ceiling: budget.ceiling,
        end_date: new Date(formData.closingDate).toISOString(),
        stage: formData.publishStatus === 'public' ? 'live' : 'draft'
      };
      await apiService.updateTender(id, updateData);
      setToast({ message: 'Tender updated successfully!', type: 'success' });
      
      // Redirect after showing toast
      setTimeout(() => {
        navigate('/tender-manager');
      }, 1500);
    } catch (error) {
      console.error('Failed to update tender:', error);
      setToast({ message: 'Failed to update tender. Please try again.', type: 'error' });
    }
  };

  const fillDemoData = () => {
    const today = new Date();
    const nextMonth = new Date(today);
    nextMonth.setMonth(nextMonth.getMonth() + 1);
    
    setFormData({
      ...formData,
      title: 'Supply of 4 sq mm FRLS copper wire for depot rewiring',
      estimatedValue: '15000',
      earnestMoneyDeposit: '300',
      closingDate: nextMonth.toISOString().split('T')[0],
      description: 'Supply 100 metres of 4 sq mm FRLS copper wire. Delivery within 14 days. Payment net 30 days.'
    });
  };

  const handleStageToggle = () => {
    const newStatus = formData.publishStatus === 'draft' ? 'public' : 'draft';
    setFormData(prev => ({ ...prev, publishStatus: newStatus }));
  };

  const isLive = formData.publishStatus === 'public';

  return (
    <Page>
      <PageHeader
        eyebrow={<BackToTenders onClick={() => navigate('/tender-manager')} />}
        title="Update Tender"
        description="Edit tender information"
        meta={id && <><span className="font-semibold text-ink bt-num">{id}</span><StatusBadge status={isLive ? 'live' : 'draft'} /></>}
        actions={<Button type="button" variant="secondary" onClick={fillDemoData}>Fill Demo Data</Button>}
      />

      <form onSubmit={handleSubmit} className="mx-auto max-w-[880px] space-y-6">
        <TenderBasicSection values={formData} onChange={handleInputChange}
          titlePlaceholder="e.g., Supply & Installation of 11KV Underground Cables" />

        {/* Stage */}
        <Card strong as="section" className="p-6">
          <CardHeader title="Stage" description="Draft or Live." />
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleStageToggle}
              aria-pressed={isLive}
              className={cx('inline-flex items-center gap-2 rounded-btn border-[1.5px] border-line px-4 py-2 text-sm font-semibold text-ink transition-colors',
                isLive ? 'bg-mint hover:bg-accent' : 'bg-subtle hover:bg-canvas')}
            >
              {isLive ? (
                <>
                  <Eye className="h-4 w-4" />
                  Live
                </>
              ) : (
                <>
                  <EyeOff className="h-4 w-4" />
                  Draft
                </>
              )}
            </button>
            <span className="text-[13px] text-muted">Click to switch to {isLive ? 'Draft' : 'Live'}. The change is saved with the form.</span>
          </div>
        </Card>

        <Notice tone="info" title="Catalogue requirements and tender documents">
          These are not edited on this page. This form updates the basic information and stage only.
        </Notice>

        <TenderFormActions onCancel={() => navigate('/tender-manager')} submitLabel="Update Tender" />
      </form>

      {toast && <TenderToast toast={toast} onClose={() => setToast(null)} />}
    </Page>
  );
}
