import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  ArrowRightLeft,
  BarChart3,
  Building2,
  Calendar,
  ClipboardCheck,
  FileCheck2,
  FileSpreadsheet,
  GitCompareArrows,
  Landmark,
  Percent,
} from 'lucide-react'
import { setActiveCompanyId } from '../../lib/api'
import { useCompanyContext } from '../../hooks/useAccounting'
import type { DraftPurchasePayloadDTO } from '../../hooks/useIndiaTax'
import { Badge } from '../../components/ui/Badge'
import { Gstr1Tab } from './Gstr1Tab'
import { Gstr2bImsTab } from './Gstr2bImsTab'
import { Gstr3bSetoffTab } from './Gstr3bSetoffTab'
import { EinvoiceTab } from './EinvoiceTab'
import { TdsComplianceTab } from './TdsComplianceTab'
import { YtdGstReconTab } from './YtdGstReconTab'
import { Gstr9AnnualTab } from './Gstr9AnnualTab'
import { CaComplianceBoardTab } from './CaComplianceBoardTab'

export type IndiaTaxTab =
  | 'gstr1'
  | 'gstr2b'
  | 'gstr3b'
  | 'einvoice'
  | 'tds'
  | 'ytd-recon'
  | 'gstr9'
  | 'ca-board'

const PERIOD_OPTIONS: Array<{ value: string; label: string }> = [
  { value: '042026', label: 'Apr 2026 (042026)' },
  { value: '052026', label: 'May 2026 (052026)' },
  { value: '062026', label: 'Jun 2026 (062026)' },
  { value: '072026', label: 'Jul 2026 (072026)' },
  { value: '082026', label: 'Aug 2026 (082026)' },
  { value: '092026', label: 'Sep 2026 (092026)' },
  { value: '102026', label: 'Oct 2026 (102026)' },
  { value: '112026', label: 'Nov 2026 (112026)' },
  { value: '122026', label: 'Dec 2026 (122026)' },
  { value: '012027', label: 'Jan 2027 (012027)' },
  { value: '022027', label: 'Feb 2027 (022027)' },
  { value: '032027', label: 'Mar 2027 (032027)' },
]

const TABS: Array<{
  id: IndiaTaxTab
  label: string
  icon: typeof FileSpreadsheet
}> = [
  { id: 'gstr1', label: 'GSTR-1 Export', icon: FileSpreadsheet },
  { id: 'gstr2b', label: 'GSTR-2B & IMS Recon', icon: GitCompareArrows },
  { id: 'gstr3b', label: 'GSTR-3B Set-Off', icon: ArrowRightLeft },
  { id: 'einvoice', label: 'E-Invoice INV-01', icon: FileCheck2 },
  { id: 'tds', label: 'TDS & Form 26Q', icon: Percent },
  { id: 'ytd-recon', label: 'YTD Recon', icon: BarChart3 },
  { id: 'gstr9', label: 'GSTR-9 / 9C', icon: ClipboardCheck },
  { id: 'ca-board', label: 'CA Board', icon: Building2 },
]

export interface ComplianceHubPageProps {
  activeTab: IndiaTaxTab
  onChangeTab: (tab: IndiaTaxTab) => void
  onDraftPurchaseFrom2b: (payload: DraftPurchasePayloadDTO) => void
  onNavigateTrialBalance: () => void
  onNotify: (message: string) => void
}

export function ComplianceHubPage({
  activeTab,
  onChangeTab,
  onDraftPurchaseFrom2b,
  onNavigateTrialBalance,
  onNotify,
}: ComplianceHubPageProps) {
  const queryClient = useQueryClient()
  const companyQuery = useCompanyContext()
  const [period, setPeriod] = useState('112026')

  const handleSwitchCompanyAndOpenYtd = (companyId: number, companyName: string) => {
    setActiveCompanyId(companyId)
    void queryClient.invalidateQueries()
    onChangeTab('ytd-recon')
    onNotify(`Switched active company to ${companyName} & opened YTD GST Recon.`)
  }

  return (
    <div className="space-y-4">
      {/* Shared Period Selector Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border-subtle pb-4 print:hidden">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <Landmark className="h-5 w-5 text-accent" strokeWidth={1.75} />
            <h1 className="type-h1 text-primary-text">India GST &amp; TDS Compliance Hub</h1>
            {companyQuery.data?.gstin ? (
              <Badge variant="neutral" icon={false}>
                <span className="code-mono">GSTIN: {companyQuery.data.gstin}</span>
              </Badge>
            ) : null}
          </div>
          <p className="text-[13px] text-muted-text">
            GSTR-1 v3.2.4, GSTR-2B 3-way IMS reconciliation, Rule 88A / 86B ITC optimizer, NIC INV-01 v1.1, and TDS 194C–Q / 26Q.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Calendar className="h-4 w-4 text-muted-text" strokeWidth={1.75} />
          <label htmlFor="india-tax-period" className="text-[12.5px] font-medium text-muted-text">
            Return Period:
          </label>
          <select
            id="india-tax-period"
            value={period}
            onChange={(e) => setPeriod(e.target.value)}
            className="h-[var(--control-h)] rounded-sm border border-border-input bg-surface px-3 code-mono text-[13px] font-medium text-primary-text"
          >
            {PERIOD_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* 5 Accessible Statutory Workbench Tabs */}
      <div
        role="tablist"
        aria-label="India Compliance Workbench Tabs"
        className="flex flex-wrap items-center gap-1.5 border-b border-border-subtle pb-2.5 print:hidden"
      >
        {TABS.map((tab) => {
          const Icon = tab.icon
          const selected = activeTab === tab.id
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => onChangeTab(tab.id)}
              className={
                selected
                  ? 'inline-flex items-center gap-2 rounded-sm border border-accent bg-row-selected px-3 py-1.5 text-[13px] font-semibold text-accent'
                  : 'inline-flex items-center gap-2 rounded-sm border border-border-subtle bg-surface px-3 py-1.5 text-[13px] font-medium text-muted-text hover:text-primary-text'
              }
            >
              <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              <span>{tab.label}</span>
            </button>
          )
        })}
      </div>

      {/* Active Workbench Content */}
      <div>
        {activeTab === 'gstr1' ? <Gstr1Tab period={period} onNotify={onNotify} /> : null}
        {activeTab === 'gstr2b' ? (
          <Gstr2bImsTab
            period={period}
            onDraftPurchaseFrom2b={onDraftPurchaseFrom2b}
            onNotify={onNotify}
          />
        ) : null}
        {activeTab === 'gstr3b' ? (
          <Gstr3bSetoffTab
            period={period}
            onNavigateTrialBalance={onNavigateTrialBalance}
            onNotify={onNotify}
          />
        ) : null}
        {activeTab === 'einvoice' ? <EinvoiceTab period={period} onNotify={onNotify} /> : null}
        {activeTab === 'tds' ? <TdsComplianceTab period={period} onNotify={onNotify} /> : null}
        {activeTab === 'ytd-recon' ? (
          <YtdGstReconTab defaultPeriod={period} onNotify={onNotify} />
        ) : null}
        {activeTab === 'gstr9' ? <Gstr9AnnualTab onNotify={onNotify} /> : null}
        {activeTab === 'ca-board' ? (
          <CaComplianceBoardTab
            defaultPeriod={period}
            onSwitchCompanyAndOpenYtd={handleSwitchCompanyAndOpenYtd}
          />
        ) : null}
      </div>
    </div>
  )
}
