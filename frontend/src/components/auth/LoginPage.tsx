import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../../contexts/AuthContext';
import { demoEmail, demoPassword, useBackendAuth } from '../../utils/authConfig';
import { Eye, EyeOff, User } from 'lucide-react';
import BrandMark from '../common/BrandMark';
import { Button, Field, Input, Notice } from '../ui';

/** Geometric illustration: overlapping tender documents, an evidence citation and the procurement workflow. */
function ProcurementIllustration() {
  return (
    <svg viewBox="0 0 440 320" className="h-auto w-full max-w-[440px]" role="img"
      aria-label="Illustration of tender documents with cited evidence moving through review and approval">
      {/* Back document */}
      <rect x="40" y="38" width="190" height="236" rx="14" fill="#F0F2EC" stroke="#26372D" strokeWidth="1.5" />
      <rect x="62" y="64" width="90" height="8" rx="4" fill="#DADED6" />
      <rect x="62" y="84" width="140" height="6" rx="3" fill="#DADED6" />
      <rect x="62" y="98" width="120" height="6" rx="3" fill="#DADED6" />
      {/* Front document (quotation) */}
      <rect x="96" y="70" width="200" height="226" rx="14" fill="#FFFFFF" stroke="#26372D" strokeWidth="1.5" />
      <rect x="118" y="94" width="70" height="9" rx="4.5" fill="#192820" />
      <rect x="118" y="114" width="150" height="6" rx="3" fill="#DADED6" />
      <rect x="118" y="128" width="128" height="6" rx="3" fill="#DADED6" />
      {/* Highlighted evidence line */}
      <rect x="112" y="146" width="168" height="24" rx="6" fill="#C8F2B5" />
      <rect x="120" y="155" width="110" height="6" rx="3" fill="#26372D" />
      <rect x="118" y="182" width="140" height="6" rx="3" fill="#DADED6" />
      <rect x="118" y="196" width="112" height="6" rx="3" fill="#DADED6" />
      {/* Line-item table */}
      <rect x="118" y="218" width="156" height="54" rx="8" fill="#F6F7F2" stroke="#DADED6" />
      <line x1="118" y1="236" x2="274" y2="236" stroke="#DADED6" />
      <line x1="118" y1="254" x2="274" y2="254" stroke="#DADED6" />
      <line x1="210" y1="218" x2="210" y2="272" stroke="#DADED6" />
      {/* Evidence reference card */}
      <path d="M280 158 C 300 158, 300 120, 318 120" fill="none" stroke="#26372D" strokeWidth="1.5" strokeDasharray="4 4" />
      <rect x="306" y="92" width="112" height="62" rx="12" fill="#EAE4F4" stroke="#26372D" strokeWidth="1.5" />
      <rect x="320" y="106" width="34" height="16" rx="8" fill="#FFFFFF" stroke="#26372D" strokeWidth="1.2" />
      <text x="337" y="118" textAnchor="middle" fontSize="9" fontWeight="700" fill="#192820" fontFamily="Manrope, sans-serif">p. 12</text>
      <rect x="320" y="132" width="84" height="5" rx="2.5" fill="#4E3F73" opacity="0.35" />
      <rect x="320" y="142" width="60" height="5" rx="2.5" fill="#4E3F73" opacity="0.35" />
      {/* Eligibility check */}
      <circle cx="290" cy="76" r="17" fill="#C8F2B5" stroke="#26372D" strokeWidth="1.5" />
      <path d="M282 76 l5.5 5.5 L298 70" fill="none" stroke="#192820" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
      {/* Workflow steps */}
      <g transform="translate(306 196)">
        <line x1="14" y1="14" x2="98" y2="14" stroke="#26372D" strokeWidth="1.5" />
        <circle cx="14" cy="14" r="13" fill="#FFFFFF" stroke="#26372D" strokeWidth="1.5" />
        <rect x="8" y="9" width="12" height="10" rx="2" fill="none" stroke="#192820" strokeWidth="1.5" />
        <circle cx="56" cy="14" r="13" fill="#F5F2C5" stroke="#26372D" strokeWidth="1.5" />
        <circle cx="56" cy="14" r="4" fill="#192820" />
        <circle cx="98" cy="14" r="13" fill="#C8F2B5" stroke="#26372D" strokeWidth="1.5" />
        <path d="M92 14 l4 4 L104 10" fill="none" stroke="#192820" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        <text x="14" y="46" textAnchor="middle" fontSize="9" fill="#727A73" fontFamily="Manrope, sans-serif">Extract</text>
        <text x="56" y="46" textAnchor="middle" fontSize="9" fill="#727A73" fontFamily="Manrope, sans-serif">Review</text>
        <text x="98" y="46" textAnchor="middle" fontSize="9" fill="#727A73" fontFamily="Manrope, sans-serif">Approve</text>
      </g>
    </svg>
  );
}

export const LoginPageNew = () => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const { login } = useAuth();
  const navigate = useNavigate();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email || !password) {
      setError('Please fill in all fields');
      return;
    }

    try {
      setLoading(true);
      setError('');
      const success = await login(email, password);
      if (success) {
        navigate('/dashboard');
      } else {
        setError('Invalid email or password');
      }
    } catch (err) {
      setError('Invalid email or password');
      console.error('Login error:', err);
    } finally {
      setLoading(false);
    }
  };

  const handleDemoLogin = () => {
    setEmail(demoEmail);
    setPassword(demoPassword);
    setError('');
    setError('Demo credentials loaded! Click "Sign in" to continue.');
    setTimeout(() => setError(''), 3000);
  };

  const isDemoNotice = error.includes('credentials loaded');

  return (
    <div className="min-h-screen bg-canvas p-3 sm:p-4">
      <div className="mx-auto grid min-h-[calc(100vh-1.5rem)] max-w-[1440px] gap-3 sm:min-h-[calc(100vh-2rem)] sm:gap-4 lg:grid-cols-2">
        {/* Branding */}
        <section className="flex flex-col justify-between rounded-card border-[1.5px] border-line bg-mint px-6 py-6 sm:px-10 sm:py-8 lg:px-12 lg:py-10">
          <div className="flex items-center gap-2.5">
            <BrandMark className="h-9 w-9" />
            <span className="text-[17px] font-bold tracking-tight text-ink">BidTrust AI</span>
          </div>
          <div className="mt-8 lg:mt-0">
            <h1 className="max-w-md text-[30px] font-[750] leading-[1.15] tracking-[-0.02em] text-ink sm:text-[36px] lg:text-[40px]">
              Intelligent procurement starts here.
            </h1>
            <p className="mt-4 max-w-md text-[15px] leading-relaxed text-[#3E4740]">
              Evaluate supplier quotations against tender requirements. Every finding cites the page it came from,
              policy rules decide eligibility, and a person approves every award.
            </p>
          </div>
          <div className="hidden justify-center py-6 lg:flex">
            <ProcurementIllustration />
          </div>
          <p className="hidden text-xs text-[#4A524B] lg:block">Quotations in any format · Cited tender evidence · Human approval before any order</p>
        </section>

        {/* Sign-in form */}
        <section className="flex items-center justify-center rounded-card bg-surface px-6 py-10 sm:px-10 lg:border lg:border-hairline">
          <div className="w-full max-w-[380px]">
            <h2 className="text-[26px] font-[750] tracking-[-0.01em] text-ink">Welcome back</h2>
            <p className="mt-1 text-sm text-muted">Sign in to your BidTrust workspace.</p>

            <form className="mt-7 space-y-4" onSubmit={handleSubmit}>
              {error && (
                <Notice tone={isDemoNotice ? 'success' : 'error'}>{error}</Notice>
              )}

              <Field label="Email address" htmlFor="email">
                <Input
                  id="email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  placeholder="you@company.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </Field>

              <Field label="Password" htmlFor="password">
                <div className="relative">
                  <Input
                    id="password"
                    name="password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="current-password"
                    required
                    className="pr-10"
                    placeholder="Enter your password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                  />
                  <button
                    type="button"
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute inset-y-0 right-0 flex items-center px-3 text-muted hover:text-ink"
                    onClick={() => setShowPassword(!showPassword)}
                  >
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </Field>

              <Button type="submit" variant="primary" loading={loading} className="w-full justify-center">
                Sign in
              </Button>

              {!useBackendAuth && (
                <>
                  <div className="flex items-center gap-3 text-xs text-muted" aria-hidden>
                    <span className="h-px flex-1 bg-hairline" />or<span className="h-px flex-1 bg-hairline" />
                  </div>
                  <Button type="button" variant="secondary" icon={<User className="h-4 w-4" />} onClick={handleDemoLogin}
                    className="w-full justify-center">
                    Demo Login
                  </Button>
                </>
              )}

              <p className="pt-1 text-xs text-muted">
                {useBackendAuth
                  ? `Demo sign-in: ${demoEmail} with the password provided by the deployment owner. The server checks it; there is no password reset.`
                  : 'Demo sign-in: admin@demo.com · demo123. This is a built-in sandbox account with no password reset.'}
              </p>
            </form>

            <p className="mt-10 text-xs text-muted">© 2025 BidTrust AI</p>
          </div>
        </section>
      </div>
    </div>
  );
};
