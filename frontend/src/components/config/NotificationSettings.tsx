import { ReactNode, useEffect, useState } from 'react';
import apiService from '../../services/api';
import { Bell, Mail, Smartphone } from 'lucide-react';
import { Button, Card, CardHeader, Field, Input, Notice, SettingRow, Switch } from '../ui';

export function NotificationSettings() {
  const [settings, setSettings] = useState({
    email: {
      enabled: true,
      address: 'admin@demo.com',
      planGenerated: true,
      maintenanceAlerts: true,
      systemUpdates: false,
      weeklyReports: true,
    },
    push: {
      enabled: false,
      planGenerated: false,
      maintenanceAlerts: true,
      criticalAlerts: true,
      systemStatus: false,
    },
    inApp: {
      enabled: true,
      planGenerated: true,
      maintenanceAlerts: true,
      systemUpdates: true,
      achievements: true,
    },
  });

  const handleToggle = (category: string, key: string) => {
    setSettings(prev => ({
      ...prev,
      [category]: {
        ...prev[category as keyof typeof prev],
        [key]: !prev[category as keyof typeof prev][key as keyof typeof prev[keyof typeof prev]],
      },
    }));
  };

  const [message, setMessage] = useState('');
  useEffect(() => {
    apiService.getPreferences('notifications').then(value => { if (value) setSettings(value); })
      .catch((failure: Error) => setMessage(failure.message));
  }, []);
  const saveSettings = async () => {
    setMessage('');
    try {
      await apiService.savePreferences('notifications', settings);
      setMessage('Preferences saved. This demo stores them only; it sends no email, push or in-app notifications.');
    } catch (failure) {
      setMessage(failure instanceof Error ? `Not saved: ${failure.message}` : 'Not saved.');
    }
  };
  // Success is reported only by saveSettings after the backend confirms; everything else is a failure message.
  const saved = message.startsWith('Preferences saved');

  const isOn = (category: keyof typeof settings, key: string) => Boolean((settings[category] as Record<string, unknown>)[key]);
  const rows = (category: keyof typeof settings, items: { key: string; label: string; description: string }[]) =>
    items.map(item => (
      <SettingRow key={item.key} label={item.label} description={item.description}
        control={<Switch checked={isOn(category, item.key)} label={item.label} onChange={() => handleToggle(category, item.key)} />} />
    ));

  const channel = (category: keyof typeof settings, title: string, description: string, icon: ReactNode, children: ReactNode) => (
    <Card as="section" className="p-6">
      <CardHeader icon={icon} title={title} description={description}
        actions={<Switch checked={isOn(category, 'enabled')} label={`Enable ${title}`} onChange={() => handleToggle(category, 'enabled')} />} />
      {children && <div className="mt-3 border-t border-hairline">{children}</div>}
    </Card>
  );

  return (
    <div className="space-y-4">
      <Card strong as="section" className="p-6">
        <CardHeader
          title="Notification preferences"
          description="Choose how and when you receive notifications. Preferences are stored in MongoDB; this demo does not send notifications."
          actions={<Button variant="primary" onClick={() => void saveSettings()}>Save Changes</Button>}
        />
        {message && <Notice tone={saved ? 'success' : 'error'} className="mt-4">{message}</Notice>}
      </Card>

      {channel('email', 'Email', 'Detailed reports and summaries.', <Mail className="h-[18px] w-[18px]" />, settings.email.enabled && <>
        <div className="border-b border-hairline py-4">
          <Field label="Email address" htmlFor="notification-email" hint="Where email notifications would be delivered.">
            <Input
              id="notification-email"
              type="email"
              className="max-w-sm"
              value={settings.email.address}
              onChange={(e) => setSettings(prev => ({
                ...prev,
                email: { ...prev.email, address: e.target.value }
              }))}
            />
          </Field>
        </div>
        {rows('email', [
          { key: 'planGenerated', label: 'Evaluation completed', description: 'When a quotation evaluation finishes.' },
          { key: 'maintenanceAlerts', label: 'Policy holds and clarifications', description: 'When a supplier is held or asked to clarify.' },
          { key: 'systemUpdates', label: 'System Updates', description: 'Changes to this deployment.' },
          { key: 'weeklyReports', label: 'Weekly Reports', description: 'A weekly procurement summary.' },
        ])}
      </>)}

      {channel('push', 'Push', 'Real-time alerts on your mobile device.', <Smartphone className="h-[18px] w-[18px]" />, settings.push.enabled
        ? rows('push', [
          { key: 'planGenerated', label: 'Evaluation completed', description: 'When a quotation evaluation finishes.' },
          { key: 'maintenanceAlerts', label: 'Policy holds and clarifications', description: 'When a supplier is held or asked to clarify.' },
          { key: 'criticalAlerts', label: 'Critical Alerts', description: 'Urgent issues that need attention.' },
          { key: 'systemStatus', label: 'System Status', description: 'Provider and inference availability changes.' },
        ])
        : <p className="pt-4 text-[13px] text-muted">Enable push notifications to receive real-time alerts on your mobile device.</p>)}

      {channel('inApp', 'In-App', 'Messages while you use BidTrust.', <Bell className="h-[18px] w-[18px]" />, settings.inApp.enabled && rows('inApp', [
        { key: 'planGenerated', label: 'Evaluation completed', description: 'When a quotation evaluation finishes.' },
        { key: 'maintenanceAlerts', label: 'Policy holds and clarifications', description: 'When a supplier is held or asked to clarify.' },
        { key: 'systemUpdates', label: 'System Updates', description: 'Changes to this deployment.' },
        { key: 'achievements', label: 'Achievements', description: 'Milestones reached in the workspace.' },
      ]))}
    </div>
  );
}
