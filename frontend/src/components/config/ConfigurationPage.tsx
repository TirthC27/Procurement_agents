import { useState } from 'react';
import { AIRulesConfig } from './AIRulesConfig';
import { SystemSettings } from './SystemSettings';
import { NotificationSettings } from './NotificationSettings';
import { AccessControl } from '../common/AccessControl';
import { useAuth } from '../../contexts/AuthContext';
import { Settings, Brain, Bell, Shield, Lock } from 'lucide-react';
import { Badge, Card, CardHeader, EmptyState, Input, Notice, Page, PageHeader, SettingRow, Switch, cx } from '../ui';

type TabId = 'ai-rules' | 'system' | 'notifications' | 'security';

export function ConfigurationPage() {
  const { user } = useAuth();
  const [activeTab, setActiveTab] = useState<TabId>('ai-rules');

  // Admin-only configuration page
  return (
    <AccessControl
      allowedRoles={['admin']}
      fallback={
        <Page>
          <Card className="p-6">
            <EmptyState
              icon={<Lock className="h-5 w-5" />}
              title="Access restricted"
              description={<>System configuration is restricted to administrators only. Your current role: <span className="font-semibold">{user?.role}</span></>}
            />
          </Card>
        </Page>
      }
    >
      <ConfigurationContent activeTab={activeTab} setActiveTab={setActiveTab} />
    </AccessControl>
  );
}

function ConfigurationContent({
  activeTab,
  setActiveTab
}: {
  activeTab: string;
  setActiveTab: (tab: TabId) => void;
}) {
  const tabs: { id: TabId; label: string; hint: string; icon: typeof Brain }[] = [
    { id: 'ai-rules', label: 'Procurement Policy', hint: 'Rules every evaluation applies', icon: Brain },
    { id: 'system', label: 'System', hint: 'Stored operational preferences', icon: Settings },
    { id: 'notifications', label: 'Notifications', hint: 'Stored delivery preferences', icon: Bell },
    { id: 'security', label: 'Security', hint: 'Not enforced in this sandbox', icon: Shield },
  ];

  return (
    <Page>
      <PageHeader title="Settings" description="Procurement policy, stored preferences and security notes." />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[232px_minmax(0,1fr)]">
        <nav aria-label="Settings sections" className="lg:sticky lg:top-20 lg:self-start">
          <div className="flex flex-wrap gap-1 rounded-card border border-hairline bg-surface p-1.5 lg:flex-col">
            {tabs.map((tab) => {
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setActiveTab(tab.id)}
                  className={cx('flex flex-shrink-0 items-start gap-2.5 rounded-btn px-3 py-2.5 text-left transition-colors',
                    active ? 'bg-accent text-ink' : 'text-ink hover:bg-subtle')}
                >
                  <tab.icon className={cx('mt-0.5 h-4 w-4 flex-shrink-0', active ? 'text-ink' : 'text-muted')} />
                  <span className="min-w-0">
                    <span className="block whitespace-nowrap text-sm font-semibold">{tab.label}</span>
                    <span className={cx('hidden text-xs lg:block', active ? 'text-[#3E4740]' : 'text-muted')}>{tab.hint}</span>
                  </span>
                </button>
              );
            })}
          </div>
        </nav>

        <div className="min-w-0">
          {activeTab === 'ai-rules' && <AIRulesConfig />}
          {activeTab === 'system' && <SystemSettings />}
          {activeTab === 'notifications' && <NotificationSettings />}
          {activeTab === 'security' && <SecuritySettings />}
        </div>
      </div>
    </Page>
  );
}

function SecuritySettings() {
  return (
    <Card strong as="section" className="p-6">
      <CardHeader title="Security" description="Session and password policy for this deployment."
        actions={<Badge tone="outline">Not enforced</Badge>} />
      <Notice tone="warning" className="mt-4">
        Unavailable in this sandbox: the demo uses one built-in account, so these controls are not enforced.
        Inference spending limits and the pause switch are under Admin › System.
      </Notice>
      <div className="mt-2">
        <SettingRow
          label="Session timeout"
          description="Minutes of inactivity before sign-out."
          control={<Input aria-label="Session timeout (minutes)" type="number" disabled className="w-28" defaultValue={30} />}
        />
        <SettingRow label="Require uppercase letters" description="Password policy." control={<Switch checked label="Require uppercase letters" disabled onChange={() => undefined} />} />
        <SettingRow label="Require numbers" description="Password policy." control={<Switch checked label="Require numbers" disabled onChange={() => undefined} />} />
      </div>
    </Card>
  );
}
