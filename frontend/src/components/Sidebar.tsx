import React from 'react';
import {
  Activity, CreditCard, GitBranch, Heart, PanelLeft, PanelLeftClose, Search, Settings, ShieldCheck,
} from 'lucide-react';
import { BrandIcon } from './BrandIcon';
import { SubscriptionInfo } from '../types';

interface SidebarProps {
  activeTab: string;
  setActiveTab: (tab: any) => void;
  needsYou?: number;
  onOpenSupportUpi?: () => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  subscriptionInfo?: SubscriptionInfo | null;
}

export const Sidebar: React.FC<SidebarProps> = ({
  activeTab,
  setActiveTab,
  needsYou = 0,
  onOpenSupportUpi,
  isCollapsed = false,
  onToggleCollapse,
  subscriptionInfo,
}) => {
  const pendingPayments = subscriptionInfo?.pending_admin_upi_count ?? 0;
  const showUpgrade = Boolean(
    subscriptionInfo?.trial_active || (subscriptionInfo?.tier === 'starter' && !subscriptionInfo?.free_beta_mode)
  );

  const item = (
    id: string,
    label: string,
    Icon: React.ElementType,
    badge = 0,
    badgeLabel = ''
  ) => {
    const active = activeTab === id;
    return (
      <button
        key={id}
        type="button"
        onClick={() => setActiveTab(id)}
        aria-current={active ? 'page' : undefined}
        title={isCollapsed ? label : undefined}
        className={`relative flex min-h-[44px] w-full items-center gap-3 rounded-lg px-3 text-left text-[15px] transition ${
          active ? 'bg-nav-active font-bold text-white' : 'text-nav-text hover:bg-nav-active hover:text-white'
        } ${isCollapsed ? 'justify-center' : ''}`}
      >
        <Icon className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
        <span className={isCollapsed ? 'sr-only' : 'flex-1'}>{label}</span>
        {badge > 0 && (
          <span
            aria-label={`${badge} ${badgeLabel}`}
            className={`flex h-[22px] min-w-[22px] items-center justify-center rounded-full bg-badge px-1.5 text-[13px] font-bold text-badge-ink ${
              isCollapsed ? 'absolute -right-1 -top-1' : ''
            }`}
          >
            {badge}
          </span>
        )}
      </button>
    );
  };

  return (
    <aside
      className={`fixed bottom-0 left-0 top-0 z-30 flex flex-col gap-7 overflow-y-auto bg-nav py-6 text-white transition-all duration-300 ${
        isCollapsed ? 'w-20 px-3' : 'w-60 px-4'
      }`}
    >
      <div className={`flex items-center gap-2.5 ${isCollapsed ? 'flex-col' : 'px-2'}`}>
        <BrandIcon size={30} showBadge={false} />
        {!isCollapsed && <span className="flex-1 font-display text-xl font-bold">IssueToPR</span>}
        <button
          type="button"
          onClick={onToggleCollapse}
          aria-label={isCollapsed ? 'Expand menu' : 'Collapse menu'}
          title={isCollapsed ? 'Expand menu (Ctrl+B)' : 'Collapse menu (Ctrl+B)'}
          className="flex h-9 w-9 items-center justify-center rounded-lg text-nav-text hover:bg-nav-active hover:text-white"
        >
          {isCollapsed ? <PanelLeft className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </button>
      </div>

      <nav aria-label="Main" className="flex flex-col gap-1">
        {item('issues', 'Find issues', Search)}
        {item('work', 'My work', GitBranch, needsYou, 'need you')}
        {item('history', 'Activity', Activity)}
      </nav>

      <div className="mt-auto flex flex-col gap-1">
        {subscriptionInfo?.is_admin && item('admin', 'Admin console', ShieldCheck, pendingPayments, 'payments to review')}
        {item('billing', showUpgrade ? 'Upgrade plan' : 'Plans and billing', CreditCard)}
        {item('settings', 'Settings', Settings)}
        {onOpenSupportUpi && (
          <button
            type="button"
            onClick={onOpenSupportUpi}
            title="Support the project via UPI"
            className={`flex min-h-[44px] w-full items-center gap-3 rounded-lg border border-nav-line px-3 text-left text-sm text-white hover:bg-nav-active ${
              isCollapsed ? 'justify-center' : ''
            }`}
          >
            <Heart className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
            <span className={isCollapsed ? 'sr-only' : ''}>Support via UPI</span>
          </button>
        )}
      </div>
    </aside>
  );
};
