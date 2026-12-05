import { useEffect, useState } from 'react';
import apiService from '../../services/api';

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

  if (error) return <p role="alert" className="text-sm text-red-700">{error}</p>;
  if (!policy) return <p className="text-sm text-gray-500">Loading procurement policy…</p>;
  const rules = [
    { name: 'Maximum delivery time', value: `${policy.max_delivery_days} days`, effect: 'Longer delivery is a hard hold.' },
    { name: 'Minimum payment terms', value: `${policy.min_payment_days} days`, effect: 'Shorter terms are a hard hold.' },
    { name: 'Supplier on-time history', value: `≥ ${policy.min_on_time_pct}%`, effect: 'Lower history is a hard hold.' },
    { name: 'Historical price band', value: `±${policy.price_review_percent}% of median`, effect: 'Outside the band is flagged for review.' },
    { name: 'Arithmetic tolerance', value: `${policy.arithmetic_tolerance_paise} paise`, effect: 'Printed totals must match normalized lines.' },
    { name: 'GST and company registration', value: 'Required', effect: 'Unverified suppliers are held (mock register).' },
  ];
  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-lg font-semibold text-gray-900">Procurement policy {policy.id}</h3>
        <p className="text-sm text-gray-600 mt-1">These deterministic rules run after SIE extraction and catalogue matching. AI never overrides them,
          and approval remains a human step. The policy is fixed for this demo, so it is shown read-only.</p>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {rules.map(rule => <div key={rule.name} className="bg-white border border-gray-200 rounded-lg p-4">
          <div className="flex items-center justify-between"><h4 className="font-medium text-gray-900">{rule.name}</h4>
            <span className="text-sm font-semibold text-blue-700">{rule.value}</span></div>
          <p className="text-sm text-gray-600 mt-1">{rule.effect}</p>
        </div>)}
      </div>
      <div className="bg-gray-50 border border-gray-200 rounded-lg p-4">
        <h4 className="font-medium text-gray-900 mb-2">Ranking weights for eligible quotes</h4>
        <div className="space-y-2">{Object.entries(policy.ranking).map(([name, weight]) => <div key={name} className="flex items-center justify-between text-sm">
          <span className="capitalize text-gray-900">{name.replace(/_/g, ' ')}</span><span className="text-gray-600">{weight}%</span>
        </div>)}</div>
      </div>
    </div>
  );
}
