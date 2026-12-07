import { useEffect, useState } from 'react';
import apiService from '../../services/api';
import { Badge, Card, CardHeader, ErrorState, LoadingState, SettingRow } from '../ui';

type Policy = {
  id: string; currency: string; max_delivery_days: number; min_payment_days: number; min_on_time_pct: number;
  price_review_percent: number; arithmetic_tolerance_paise: number; ranking: Record<string, number>;
};

/** Read-only view of the deterministic procurement policy that every quotation evaluation applies. */
export function AIRulesConfig() {
  const [policy, setPolicy] = useState<Policy>();
  const [error, setError] = useState('');
  useEffect(() => {
    apiService.getProcurementMetadata().then((value: { policy: Policy }) => setPolicy(value.policy))
      .catch((failure: Error) => setError(failure.message));
  }, []);

  if (error) return <Card className="p-6"><ErrorState title="Procurement policy unavailable" message={<span role="alert">{error}</span>} /></Card>;
  if (!policy) return <Card className="p-6"><LoadingState label="Loading procurement policy…" /></Card>;
  const rules = [
    { name: 'Maximum delivery time', value: `${policy.max_delivery_days} days`, effect: 'Longer delivery is a hard hold.' },
    { name: 'Minimum payment terms', value: `${policy.min_payment_days} days`, effect: 'Shorter terms are a hard hold.' },
    { name: 'Supplier on-time history', value: `≥ ${policy.min_on_time_pct}%`, effect: 'Lower history is a hard hold.' },
    { name: 'Historical price band', value: `±${policy.price_review_percent}% of median`, effect: 'Outside the band is flagged for review.' },
    { name: 'Arithmetic tolerance', value: `${policy.arithmetic_tolerance_paise} paise`, effect: 'Printed totals must match normalized lines.' },
    { name: 'GST and company registration', value: 'Required', effect: 'Unverified suppliers are held (mock register).' },
  ];
  const valueChip = (text: string) => <span className="inline-flex rounded-btn bg-subtle px-3 py-1.5 text-sm font-semibold text-ink bt-num">{text}</span>;
  return (
    <div className="space-y-4">
      <Card strong as="section" className="p-6">
        <CardHeader
          title={`Procurement policy ${policy.id}`}
          description="These deterministic rules run after SIE extraction and catalogue matching. AI never overrides them, and approval remains a human step. The policy is fixed for this demo, so it is shown read-only."
          actions={<Badge tone="outline">Read-only</Badge>}
        />
        <div className="mt-2">
          {rules.map(rule => <SettingRow key={rule.name} label={rule.name} description={rule.effect} control={valueChip(rule.value)} />)}
        </div>
      </Card>

      <Card as="section" className="p-6">
        <CardHeader title="Ranking weights for eligible quotes" description="How eligible quotations are ordered once every hard rule passes." />
        <div className="mt-2">
          {Object.entries(policy.ranking).map(([name, weight]) => (
            <SettingRow key={name} label={<span className="capitalize">{name.replace(/_/g, ' ')}</span>} control={valueChip(`${weight}%`)} />
          ))}
        </div>
      </Card>
    </div>
  );
}
