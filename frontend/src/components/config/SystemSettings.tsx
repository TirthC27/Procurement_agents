import { ReactNode, useEffect, useState } from 'react';
import apiService from '../../services/api';
import { Save, RefreshCw, Database, Clock, Wrench } from 'lucide-react';
import { Button, Card, CardHeader, Input, Notice, Select, SettingRow, Switch } from '../ui';

export function SystemSettings() {
  const [settings, setSettings] = useState({
    autoRefreshInterval: 30,
    dataRetention: 90,
    maxConcurrentPlans: 3,
    enableAutoBackup: true,
    backupFrequency: 24,
    debugMode: false,
    apiTimeout: 30,
    maxFileSize: 10,
  });

  const handleSettingChange = (key: string, value: any) => {
    setSettings(prev => ({ ...prev, [key]: value }));
  };

  const [message, setMessage] = useState('');
  useEffect(() => {
    apiService.getPreferences('system').then(value => { if (value) setSettings(value); })
      .catch((failure: Error) => setMessage(failure.message));
  }, []);
  const saveSettings = async () => {
    setMessage('');
    try {
      await apiService.savePreferences('system', settings);
      setMessage('Settings saved to MongoDB. Inference limits are configured in the backend environment and Admin › System.');
    } catch (failure) {
      setMessage(failure instanceof Error ? `Not saved: ${failure.message}` : 'Not saved.');
    }
  };
  // Success is reported only by saveSettings after the backend confirms; everything else is a failure message.
  const saved = message.startsWith('Settings saved');

  const resetToDefaults = () => {
    setSettings({
      autoRefreshInterval: 30,
      dataRetention: 90,
      maxConcurrentPlans: 3,
      enableAutoBackup: true,
      backupFrequency: 24,
      debugMode: false,
      apiTimeout: 30,
      maxFileSize: 10,
    });
  };

  const group = (title: string, icon: ReactNode, children: ReactNode) => (
    <Card as="section" className="p-6">
      <CardHeader icon={icon} title={title} />
      <div className="mt-2">{children}</div>
    </Card>
  );
  const numberInput = (key: keyof typeof settings, label: string, min: number, max: number) => (
    <Input
      type="number"
      aria-label={label}
      min={min}
      max={max}
      className="w-28"
      value={settings[key] as number}
      onChange={(e) => handleSettingChange(key, parseInt(e.target.value))}
    />
  );

  return (
    <div className="space-y-4">
      <Card strong as="section" className="p-6">
        <CardHeader
          title="System settings"
          description="System-wide preferences and operational parameters, stored in MongoDB."
          actions={<>
            <Button icon={<RefreshCw className="h-4 w-4" />} onClick={resetToDefaults}>Reset</Button>
            <Button variant="primary" icon={<Save className="h-4 w-4" />} onClick={() => void saveSettings()}>Save</Button>
          </>}
        />
        {message && <Notice tone={saved ? 'success' : 'error'} className="mt-4">{message}</Notice>}
      </Card>

      {group('Data refresh', <RefreshCw className="h-[18px] w-[18px]" />, <>
        <SettingRow label="Auto refresh interval (seconds)" description="How often dashboards refresh automatically."
          control={numberInput('autoRefreshInterval', 'Auto refresh interval (seconds)', 5, 300)} />
        <SettingRow label="API timeout (seconds)" description="Maximum time to wait for API responses."
          control={numberInput('apiTimeout', 'API timeout (seconds)', 10, 120)} />
      </>)}

      {group('Evaluations', <Clock className="h-[18px] w-[18px]" />, <>
        <SettingRow label="Max concurrent evaluations" description="Stored preference only; the backend runs two evaluation workers."
          control={
            <Select
              aria-label="Max concurrent evaluations"
              className="w-44"
              value={settings.maxConcurrentPlans}
              onChange={(e) => handleSettingChange('maxConcurrentPlans', parseInt(e.target.value))}
            >
              <option value={1}>1 evaluation</option>
              <option value={2}>2 evaluations</option>
              <option value={3}>3 evaluations</option>
              <option value={5}>5 evaluations</option>
            </Select>
          } />
        <SettingRow label="Max upload file size (MB)" description="Maximum size for CSV data uploads."
          control={numberInput('maxFileSize', 'Max upload file size (MB)', 1, 100)} />
      </>)}

      {group('Data management', <Database className="h-[18px] w-[18px]" />, <>
        <SettingRow label="Data retention period (days)" description="How long to keep historical data."
          control={numberInput('dataRetention', 'Data retention period (days)', 30, 365)} />
        <SettingRow label="Enable auto backup" description="Automatically back up system data."
          control={<Switch checked={settings.enableAutoBackup} label="Enable auto backup"
            onChange={() => handleSettingChange('enableAutoBackup', !settings.enableAutoBackup)} />} />
        {settings.enableAutoBackup && (
          <SettingRow label="Backup frequency" description="How often a backup runs."
            control={
              <Select
                aria-label="Backup frequency"
                className="w-44"
                value={settings.backupFrequency}
                onChange={(e) => handleSettingChange('backupFrequency', parseInt(e.target.value))}
              >
                <option value={6}>Every 6 hours</option>
                <option value={12}>Every 12 hours</option>
                <option value={24}>Daily</option>
                <option value={168}>Weekly</option>
              </Select>
            } />
        )}
      </>)}

      {group('Advanced', <Wrench className="h-[18px] w-[18px]" />, <>
        <SettingRow label="Debug mode" description="Enable detailed logging for troubleshooting."
          control={<Switch checked={settings.debugMode} label="Debug mode"
            onChange={() => handleSettingChange('debugMode', !settings.debugMode)} />} />
        {settings.debugMode && (
          <Notice tone="warning" className="mt-3">
            Debug mode may impact performance and generate large log files. Only enable when troubleshooting issues.
          </Notice>
        )}
      </>)}
    </div>
  );
}
