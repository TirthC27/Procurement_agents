import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import Joyride, { CallBackProps, STATUS, Step } from 'react-joyride';
import {
  Building2, ChevronRight, HelpCircle, FileText, FlaskConical, LayoutDashboard, LogOut, Menu, MessagesSquare,
  PanelLeftClose, PanelLeftOpen, PhoneCall, Settings, ShieldCheck, Truck, X, LucideIcon,
} from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { cx } from './ui';
import BrandMark from './common/BrandMark';

type NavItem = { name: string; href: string; icon: LucideIcon; match?: (path: string) => boolean; tour?: string };

const NAV: NavItem[] = [
  { name: 'Dashboard', href: '/dashboard', icon: LayoutDashboard, match: p => p === '/dashboard' || p.startsWith('/dashboard/'), tour: 'dashboard' },
  { name: 'Tender Manager', href: '/tender-manager', icon: FileText, match: p => p.startsWith('/tender-manager'), tour: 'tender-manager' },
  { name: 'Vendors', href: '/vendors', icon: Building2, match: p => p.startsWith('/vendors') || p.startsWith('/vendor/') },
  { name: 'Procure OS', href: '/procure-os', icon: PhoneCall, tour: 'procure-os' },
  { name: 'ConsultOS', href: '/consult-os', icon: MessagesSquare, match: p => p.startsWith('/consult-os'), tour: 'consult-os' },
  { name: 'ERP System', href: '/erp', icon: Truck },
  { name: 'AI Lab', href: '/hackathon-demo', icon: FlaskConical, tour: 'ai-lab' },
];
const SYSTEM_NAV: NavItem[] = [
  { name: 'Admin', href: '/admin', icon: ShieldCheck },
  { name: 'Settings', href: '/config', icon: Settings },
];

/** Breadcrumb for the current route. Detail routes show the record identifier from the URL. */
function crumbs(pathname: string): { label: string; href?: string }[] {
  const parts = pathname.split('/').filter(Boolean).map(decodeURIComponent);
  const [root, second, third] = parts;
  switch (root) {
    case 'dashboard': return second === 'tender' ? [{ label: 'Dashboard', href: '/dashboard' }, { label: third || '' }, { label: 'Stage board' }] : [{ label: 'Dashboard' }];
    case 'tender-manager':
      if (!second) return [{ label: 'Tenders' }];
      if (second === 'create') return [{ label: 'Tenders', href: '/tender-manager' }, { label: 'Create tender' }];
      if (second === 'update') return [{ label: 'Tenders', href: '/tender-manager' }, { label: third || '', href: `/tender-manager/${third}` }, { label: 'Edit' }];
      return [{ label: 'Tenders', href: '/tender-manager' }, { label: second }];
    case 'vendors': return [{ label: 'Suppliers' }];
    case 'vendor': return [{ label: 'Suppliers', href: '/vendors' }, { label: second || '' }];
    case 'procure-os': return [{ label: 'Procure OS' }];
    case 'consult-os': return second ? [{ label: 'ConsultOS', href: '/consult-os' }, { label: second }] : [{ label: 'ConsultOS' }];
    case 'erp': return [{ label: 'Purchase orders' }];
    case 'hackathon-demo': return [{ label: 'AI Lab' }];
    case 'admin': return [{ label: 'Admin' }];
    case 'config': return [{ label: 'Settings' }];
    default: return [{ label: 'BidTrust AI' }];
  }
}

const TOUR: Step[] = [
  { target: '[data-tour="dashboard"]', content: 'Start here: see which tenders and supplier evaluations need your attention.', disableBeacon: true, placement: 'right' },
  { target: '[data-tour="tender-manager"]', content: 'Create tenders, review supplier submissions and move evaluations from RFI to award.', placement: 'right' },
  { target: '[data-tour="consult-os"]', content: 'Ask questions about a tender PDF. Every answer cites the source page.', placement: 'right' },
  { target: '[data-tour="procure-os"]', content: 'Negotiate with a supplier by voice note or live call. Revised offers become new quotation versions.', placement: 'right' },
  { target: '[data-tour="ai-lab"]', content: 'Run demonstration scenarios, inspect model traces and open the approval screen.', placement: 'right' },
];

export default function LayoutNew() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [preferCollapsed, setCollapsed] = useState(() => localStorage.getItem('bt.sidebar') === 'collapsed');
  // Tablets (768–1023px) always use the icon rail; the saved preference applies from 1024px.
  const [desktop, setDesktop] = useState(() => window.matchMedia('(min-width: 1024px)').matches);
  useEffect(() => {
    const media = window.matchMedia('(min-width: 1024px)');
    const update = () => setDesktop(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  const collapsed = preferCollapsed || !desktop;
  const [mobileOpen, setMobileOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [runTour, setRunTour] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => { localStorage.setItem('bt.sidebar', preferCollapsed ? 'collapsed' : 'expanded'); }, [preferCollapsed]);
  useEffect(() => { setMobileOpen(false); setMenuOpen(false); }, [location.pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: MouseEvent) => { if (!menuRef.current?.contains(event.target as Node)) setMenuOpen(false); };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [menuOpen]);

  const handleLogout = async () => {
    try { await logout(); } catch (error) { console.error('Logout error:', error); }
    navigate('/login');
  };
  const onTour = (data: CallBackProps) => {
    if (([STATUS.FINISHED, STATUS.SKIPPED] as string[]).includes(data.status)) setRunTour(false);
  };
  const isActive = (item: NavItem) => item.match ? item.match(location.pathname) : location.pathname === item.href;
  const initials = `${user?.firstName?.[0] || ''}${user?.lastName?.[0] || ''}`.toUpperCase() || 'U';
  const trail = crumbs(location.pathname);

  const rail = (mobile: boolean) => {
    const wide = mobile || !collapsed;
    const link = (item: NavItem) => {
      const Icon = item.icon;
      const active = isActive(item);
      return (
        <NavLink key={item.href} to={item.href} data-tour={mobile ? undefined : item.tour} title={wide ? undefined : item.name}
          aria-current={active ? 'page' : undefined}
          className={cx('group relative flex h-10 items-center gap-3 rounded-btn text-sm font-semibold transition-colors',
            wide ? 'px-3' : 'justify-center',
            active ? 'border-[1.5px] border-line bg-surface text-ink' : 'border-[1.5px] border-transparent text-[#3E4A41] hover:bg-white/60 hover:text-ink')}>
          <Icon className="h-[18px] w-[18px] flex-shrink-0" strokeWidth={active ? 2.2 : 1.8} />
          {wide ? <span className="truncate">{item.name}</span> : (
            <span role="tooltip" className="pointer-events-none absolute left-full z-50 ml-3 hidden whitespace-nowrap rounded-lg bg-ink px-2.5 py-1 text-xs font-semibold text-white group-hover:block group-focus-visible:block">
              {item.name}
            </span>
          )}
        </NavLink>
      );
    };
    return (
      <div className="flex h-full flex-col">
        <div className={cx('flex h-14 items-center', wide ? 'justify-between px-3' : 'justify-center')}>
          <Link to="/dashboard" className="flex items-center gap-2.5" aria-label="BidTrust AI home">
            <BrandMark className="h-8 w-8" />
            {wide && <span className="text-[15px] font-[750] tracking-tight text-ink">BidTrust <span className="font-semibold text-muted">AI</span></span>}
          </Link>
          {mobile && <button type="button" aria-label="Close navigation" onClick={() => setMobileOpen(false)} className="rounded-btn p-1.5 hover:bg-white/60"><X className="h-5 w-5" /></button>}
        </div>
        <nav aria-label="Main" className="mt-4 flex-1 space-y-1 overflow-y-auto px-2.5">
          {NAV.map(link)}
        </nav>
        <div className="space-y-1 px-2.5 pb-3">
          <div className="mx-1 mb-2 border-t border-line/15" />
          {SYSTEM_NAV.map(link)}
          {!mobile && desktop && (
            <button type="button" onClick={() => setCollapsed(!collapsed)} title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              className={cx('flex h-10 w-full items-center gap-3 rounded-btn text-sm font-semibold text-muted transition-colors hover:bg-white/60 hover:text-ink', wide ? 'px-3' : 'justify-center')}>
              {collapsed ? <PanelLeftOpen className="h-[18px] w-[18px]" strokeWidth={1.8} /> : <PanelLeftClose className="h-[18px] w-[18px]" strokeWidth={1.8} />}
              {wide && <span>Collapse</span>}
            </button>
          )}
        </div>
      </div>
    );
  };

  return (
    <div className="min-h-screen bg-canvas">
      <Joyride steps={TOUR} run={runTour} continuous showProgress showSkipButton callback={onTour}
        styles={{ options: { primaryColor: '#192820', zIndex: 10000, textColor: '#192820' }, tooltip: { fontSize: 14, borderRadius: 14 }, buttonNext: { borderRadius: 10 } }}
        locale={{ back: 'Back', close: 'Close', last: 'Finish', next: 'Next', skip: 'Skip tour' }} />

      {/* Desktop rail */}
      <aside className={cx('fixed inset-y-0 left-0 z-30 hidden p-3 transition-[width] duration-200 md:block', collapsed ? 'w-[84px]' : 'w-[244px]')}>
        <div className="h-full rounded-card border-[1.5px] border-line bg-mint">{rail(false)}</div>
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden">
          <div className="absolute inset-0 bg-ink/30" onClick={() => setMobileOpen(false)} aria-hidden />
          <div className="absolute inset-y-0 left-0 w-[260px] p-3"><div className="h-full rounded-card border-[1.5px] border-line bg-mint">{rail(true)}</div></div>
        </div>
      )}

      <div className={cx('flex min-h-screen flex-col transition-[padding] duration-200', collapsed ? 'md:pl-[84px]' : 'md:pl-[244px]')}>
        <header className="sticky top-0 z-20 border-b border-hairline bg-canvas/95 backdrop-blur-sm">
          <div className="flex h-14 items-center gap-3 px-4 sm:px-6 lg:px-8">
            <button type="button" aria-label="Open navigation" onClick={() => setMobileOpen(true)} className="-ml-1 rounded-btn p-2 hover:bg-subtle md:hidden"><Menu className="h-5 w-5" /></button>
            <nav aria-label="Breadcrumb" className="flex min-w-0 flex-1 items-center gap-1.5 text-sm">
              {trail.map((crumb, index) => (
                <span key={index} className="flex min-w-0 items-center gap-1.5">
                  {index > 0 && <ChevronRight className="h-3.5 w-3.5 flex-shrink-0 text-muted" />}
                  {crumb.href ? <Link to={crumb.href} className="truncate font-medium text-muted hover:text-ink">{crumb.label}</Link>
                    : <span className={cx('truncate', index === trail.length - 1 ? 'font-semibold text-ink' : 'text-muted')}>{crumb.label}</span>}
                </span>
              ))}
            </nav>
            <button type="button" onClick={() => setRunTour(true)} className="hidden items-center gap-1.5 rounded-btn px-2.5 py-1.5 text-[13px] font-semibold text-muted hover:bg-subtle hover:text-ink sm:inline-flex">
              <HelpCircle className="h-4 w-4" /> Tour
            </button>
            <div className="relative" ref={menuRef}>
              <button type="button" onClick={() => setMenuOpen(!menuOpen)} aria-haspopup="menu" aria-expanded={menuOpen}
                className="flex items-center gap-2.5 rounded-full py-1 pl-1 pr-1 hover:bg-subtle sm:pr-3">
                <span className="flex h-8 w-8 items-center justify-center rounded-full border-[1.5px] border-line bg-accent text-xs font-bold text-ink">{initials}</span>
                <span className="hidden text-left sm:block">
                  <span className="block text-[13px] font-semibold leading-tight text-ink">{user?.fullName || `${user?.firstName || ''} ${user?.lastName || ''}`}</span>
                  <span className="block text-[11px] capitalize leading-tight text-muted">{user?.role}</span>
                </span>
              </button>
              {menuOpen && (
                <div role="menu" className="absolute right-0 mt-2 w-64 overflow-hidden rounded-xl border-[1.5px] border-line bg-surface py-1 shadow-pop">
                  <div className="border-b border-hairline px-4 py-3">
                    <p className="text-sm font-semibold text-ink">{user?.fullName}</p>
                    <p className="truncate text-xs text-muted">{user?.email}</p>
                  </div>
                  <Link role="menuitem" to="/admin" className="flex items-center gap-2.5 px-4 py-2 text-sm hover:bg-subtle"><ShieldCheck className="h-4 w-4" /> Account &amp; administration</Link>
                  {user?.role === 'admin' && <Link role="menuitem" to="/config" className="flex items-center gap-2.5 px-4 py-2 text-sm hover:bg-subtle"><Settings className="h-4 w-4" /> Settings</Link>}
                  <button role="menuitem" type="button" onClick={() => void handleLogout()} className="flex w-full items-center gap-2.5 px-4 py-2 text-left text-sm hover:bg-subtle"><LogOut className="h-4 w-4" /> Sign out</button>
                </div>
              )}
            </div>
          </div>
        </header>
        <main className="flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
