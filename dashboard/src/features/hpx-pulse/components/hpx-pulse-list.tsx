import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Skeleton } from '@/components/ui/skeleton'
import HpxPulseWizard from '@/features/hpx-pulse/wizard/hpx-pulse-wizard'
import {
  useDeleteHpxPulse,
  useDiagnoseHpxPulse,
  useFixHpxPulse,
  useGetHpxPulses,
  usePathPingHpxPulse,
  useRegeneratePulseTokens,
  useSyncHpxPulse,
  useUpdateHpxPulse,
  type HpxPulseDiagnoseResponse,
  type HpxPulseResponse,
  type PathPingProto,
  type PathPingTarget,
} from '@/service/api/hpx-pulse'
import PathPingPanel from '@/features/hpx-pulse/components/path-ping-panel'
import { useAdmin } from '@/hooks/use-admin'
import { hasPermission } from '@/utils/rbac'
import { cn } from '@/lib/utils'
import { formatBytes } from '@/utils/formatByte'
import {
  Activity,
  ArrowDownToLine,
  ArrowUpFromLine,
  Copy,
  KeyRound,
  Pencil,
  Plus,
  Rocket,
  RefreshCw,
  Save,
  Stethoscope,
  Timer,
  Trash2,
  Wrench,
  Zap,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'

type JoinCommandSet = {
  pulseName?: string
  controlPort?: number
  portForwards?: string[]
  iranToken?: string
  abroadToken?: string
  /** Set after an edit/regenerate that disconnected agents — they must rejoin with these tokens. */
  warning?: string
  iran?: string
  iranAlt?: string
  abroad?: string
  abroadAlt?: string
}

function JoinCommandBlock({
  label,
  primary,
  alt,
  primaryHint,
  altHint,
  onCopy,
  t,
}: {
  label: string
  primary: string
  alt?: string
  primaryHint?: string
  altHint?: string
  onCopy: (text: string, key: string) => void
  t: (k: string, o?: { defaultValue: string }) => string
}) {
  const hint =
    primaryHint ??
    t('hpxPulse.joinCommandPrimaryGithub', { defaultValue: 'Recommended (GitHub)' })
  return (
    <div className="space-y-2">
      <span className="text-muted-foreground text-sm font-medium">{label}</span>
      <div className="space-y-1.5">
        <p className="text-[10px] font-medium uppercase tracking-wide text-emerald-600 dark:text-emerald-400">
          {hint}
        </p>
        <pre className="bg-muted/80 overflow-x-auto rounded-lg border p-3 font-mono text-[11px] leading-relaxed">
          {primary}
        </pre>
        <Button size="sm" variant="secondary" className="h-8 gap-1.5" onClick={() => onCopy(primary, label)}>
          <Copy className="size-3" /> {label}
        </Button>
      </div>
      {alt ? (
        <div className="space-y-1.5">
          <p className="text-muted-foreground text-[10px] font-medium uppercase tracking-wide">
            {altHint ??
              t('hpxPulse.joinCommandAltPanel', { defaultValue: 'Alternative (panel URL)' })}
          </p>
          <pre className="bg-muted/60 overflow-x-auto rounded-lg border border-dashed p-3 font-mono text-[11px] leading-relaxed">
            {alt}
          </pre>
          <Button size="sm" variant="outline" className="h-8 gap-1.5" onClick={() => onCopy(alt, `${label} alt`)}>
            <Copy className="size-3" /> {label} (alt)
          </Button>
        </div>
      ) : null}
    </div>
  )
}

const statusTone: Record<string, string> = {
  running: 'bg-emerald-500/15 text-emerald-700 border-emerald-500/35 dark:text-emerald-400',
  starting: 'bg-sky-500/15 text-sky-700 border-sky-500/35 dark:text-sky-400',
  partial: 'bg-amber-500/15 text-amber-700 border-amber-500/35 dark:text-amber-400',
  pending_claim: 'bg-violet-500/15 text-violet-700 border-violet-500/35 dark:text-violet-400',
  stopped: 'bg-muted text-muted-foreground border-border',
  error: 'bg-destructive/15 text-destructive border-destructive/35',
  unhealthy: 'bg-orange-500/15 text-orange-700 border-orange-500/35 dark:text-orange-400',
}

function carrierLabel(carrier: string | null, t: (k: string, o?: { defaultValue: string }) => string) {
  if (carrier === 'stealth') return t('hpxPulse.carrierStealth', { defaultValue: 'STEALTH' })
  if (carrier === 'pck') return t('hpxPulse.carrierPck', { defaultValue: 'PCK' })
  if (carrier === 'tcp') return t('hpxPulse.carrierTcp', { defaultValue: 'TCP' })
  if (carrier === 'tcpmux') return t('hpxPulse.carrierTcpMux', { defaultValue: 'TCP MUX' })
  if (carrier === 'udp') return t('hpxPulse.carrierUdp', { defaultValue: 'UDP' })
  if (carrier === 'kcp') return t('hpxPulse.carrierKcp', { defaultValue: 'KCP' })
  if (carrier === 'quic') return t('hpxPulse.carrierQuic', { defaultValue: 'QUIC' })
  if (carrier === 'ws') return t('hpxPulse.carrierWs', { defaultValue: 'WS' })
  if (carrier === 'wss') return t('hpxPulse.carrierWss', { defaultValue: 'WSS' })
  if (carrier === 'wssmux') return t('hpxPulse.carrierWssMux', { defaultValue: 'WSS MUX' })
  if (carrier === 'xdi') return t('hpxPulse.carrierIcmp', { defaultValue: 'ICMP' })
  if (carrier === 'spoof') return t('hpxPulse.carrierSpoof', { defaultValue: 'SPOOF' })
  return carrier?.toUpperCase() || '—'
}

function modeLabel(tunnelMode: string, t: (k: string, o?: { defaultValue: string }) => string) {
  if (tunnelMode.startsWith('reverse_')) {
    return t('hpxPulse.modeReverse', { defaultValue: 'REVERSE' })
  }
  return t('hpxPulse.modeDirect', { defaultValue: 'DIRECT' })
}

function formatAutoRestart(minutes: number | null | undefined, t: (k: string, o?: Record<string, unknown>) => string) {
  if (!minutes || minutes < 1) return null
  if (minutes < 60) {
    return t('hpxPulse.autoRestartEveryMinutes', { defaultValue: 'Every {{n}} min', n: minutes })
  }
  if (minutes % 60 === 0) {
    const hours = minutes / 60
    return t('hpxPulse.autoRestartEveryHours', { defaultValue: 'Every {{n}}h', n: hours })
  }
  return t('hpxPulse.autoRestartEveryMinutes', { defaultValue: 'Every {{n}} min', n: minutes })
}

type AgentPresence = 'online' | 'silent' | 'waiting'

function agentPresence(claimed: boolean, online?: boolean, lastSeen?: string | null): AgentPresence {
  if (!claimed) return 'waiting'
  if (online) return 'online'
  if (lastSeen) {
    const ageMs = Date.now() - new Date(lastSeen).getTime()
    if (Number.isFinite(ageMs) && ageMs <= 180_000) return 'online'
  }
  return 'silent'
}

function AgentCell({
  label,
  presence,
  host,
  t,
}: {
  label: string
  presence: AgentPresence
  host?: string | null
  t: (k: string, o?: { defaultValue: string }) => string
}) {
  const online = presence === 'online'
  const silent = presence === 'silent'
  return (
    <div
      className={cn(
        'relative overflow-hidden rounded-xl border px-3 py-2.5',
        online
          ? 'border-emerald-500/30 bg-gradient-to-br from-emerald-500/10 to-transparent'
          : silent
            ? 'border-amber-500/35 bg-gradient-to-br from-amber-500/10 to-transparent'
            : 'border-border/70 bg-muted/30',
      )}
    >
      <div className="flex items-center gap-2">
        <span
          className={cn(
            'size-2 shrink-0 rounded-full',
            online
              ? 'bg-emerald-500 shadow-[0_0_8px_rgba(16,185,129,0.7)]'
              : silent
                ? 'bg-amber-500 shadow-[0_0_8px_rgba(245,158,11,0.55)]'
                : 'bg-muted-foreground/40',
          )}
        />
        <span className="text-muted-foreground text-[11px] font-medium tracking-wide uppercase">{label}</span>
      </div>
      <p
        className={cn(
          'mt-1 text-sm font-medium',
          online && 'text-emerald-700 dark:text-emerald-400',
          silent && 'text-amber-700 dark:text-amber-400',
        )}
      >
        {online
          ? t('hpxPulse.agentConnected', { defaultValue: 'connected' })
          : silent
            ? t('hpxPulse.agentSilent', { defaultValue: 'silent (old panel URL?)' })
            : t('hpxPulse.agentWaiting', { defaultValue: 'waiting' })}
      </p>
      {host ? (
        <p className="text-muted-foreground mt-0.5 truncate font-mono text-[10px]" dir="ltr" title={host}>
          {host}
        </p>
      ) : null}
    </div>
  )
}

const AUTO_SYNC_PRESETS = [0, 15, 30, 60, 360, 720, 1440] as const

function AutoSyncControl({
  pulse,
  disabled,
  onSave,
}: {
  pulse: HpxPulseResponse
  disabled: boolean
  onSave: (minutes: number) => Promise<void>
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [minutes, setMinutes] = useState(pulse.auto_restart_interval_minutes ?? 0)
  const [saving, setSaving] = useState(false)
  const active = Boolean(pulse.auto_restart_interval_minutes)

  useEffect(() => {
    if (!open) setMinutes(pulse.auto_restart_interval_minutes ?? 0)
  }, [open, pulse.auto_restart_interval_minutes])

  const save = async (value = minutes) => {
    setSaving(true)
    try {
      await onSave(value)
      setOpen(false)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          size="sm"
          variant={active ? 'secondary' : 'outline'}
          className={cn(
            'h-8 gap-1.5',
            active && 'border-sky-500/30 bg-sky-500/10 text-sky-700 hover:bg-sky-500/15 dark:text-sky-400',
          )}
          disabled={disabled}
        >
          <Timer className="size-3.5" />
          <span>{t('hpxPulse.autoSync', { defaultValue: 'Auto sync' })}</span>
          {active && (
            <span className="rounded bg-sky-500/15 px-1 text-[10px]">
              {formatAutoRestart(pulse.auto_restart_interval_minutes, t)}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 space-y-4">
        <div className="space-y-1">
          <p className="flex items-center gap-2 text-sm font-semibold">
            <Timer className="size-4 text-sky-500" />
            {t('hpxPulse.autoSyncTitle', { defaultValue: 'Automatic tunnel sync' })}
          </p>
          <p className="text-muted-foreground text-xs leading-relaxed">
            {t('hpxPulse.autoSyncDescription', {
              defaultValue: 'Restart and refresh both connected agents on a fixed schedule.',
            })}
          </p>
        </div>

        <div className="grid grid-cols-4 gap-2">
          {AUTO_SYNC_PRESETS.map(value => (
            <Button
              key={value}
              type="button"
              size="sm"
              variant={minutes === value ? 'default' : 'outline'}
              className="h-9 px-2 text-xs"
              onClick={() => setMinutes(value)}
            >
              {value === 0
                ? t('hpxPulse.autoRestartOff', { defaultValue: 'Off' })
                : value < 60
                  ? `${value}m`
                  : `${value / 60}h`}
            </Button>
          ))}
          <Button
            type="button"
            size="sm"
            variant={!AUTO_SYNC_PRESETS.includes(minutes as (typeof AUTO_SYNC_PRESETS)[number]) ? 'default' : 'outline'}
            className="h-9 px-2 text-xs"
            onClick={() => setMinutes(45)}
          >
            {t('hpxPulse.custom', { defaultValue: 'Custom' })}
          </Button>
        </div>

        {!AUTO_SYNC_PRESETS.includes(minutes as (typeof AUTO_SYNC_PRESETS)[number]) && (
          <div className="space-y-1.5">
            <label htmlFor={`pulse-auto-sync-${pulse.id}`} className="text-xs font-medium">
              {t('hpxPulse.minutes', { defaultValue: 'Minutes' })}
            </label>
            <Input
              id={`pulse-auto-sync-${pulse.id}`}
              type="number"
              min={1}
              max={10080}
              value={minutes}
              dir="ltr"
              onChange={event => setMinutes(Math.max(1, Math.min(10080, Number(event.target.value) || 1)))}
            />
          </div>
        )}

        <div className="flex items-center justify-between gap-2 border-t pt-3">
          <span className="text-muted-foreground text-[11px]">
            {minutes > 0
              ? formatAutoRestart(minutes, t)
              : t('hpxPulse.autoSyncDisabled', { defaultValue: 'Automatic sync is disabled' })}
          </span>
          <Button size="sm" className="h-8 gap-1.5" disabled={saving} onClick={() => void save()}>
            {saving ? <RefreshCw className="size-3.5 animate-spin" /> : <Save className="size-3.5" />}
            {t('save', { defaultValue: 'Save' })}
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}

function PulseCard({
  pulse,
  onDelete,
  onRegenerate,
  onSync,
  onDiagnose,
  onFix,
  onPathPing,
  onAutoSync,
  onEdit,
  canUpdate,
  canDelete,
  syncLoading,
  diagnoseLoading,
  fixLoading,
  pathPingLoading,
}: {
  pulse: HpxPulseResponse
  onDelete: () => void
  onRegenerate: () => void
  onSync: () => void
  onDiagnose: () => void
  onFix: () => void
  onPathPing: (opts: { proto: PathPingProto; count: number; target: PathPingTarget }) => Promise<void>
  onAutoSync: (minutes: number) => Promise<void>
  onEdit: () => void
  canUpdate: boolean
  canDelete: boolean
  syncLoading: boolean
  diagnoseLoading: boolean
  fixLoading: boolean
  pathPingLoading: boolean
}) {
  const { t, i18n } = useTranslation()
  const fa = i18n.language?.startsWith('fa')
  const top = pulse.advice?.profiles.find(p => p.profile_id === pulse.profile_id)
  const isRunning = pulse.status === 'running'
  const bothAgents = pulse.iran_claimed && pulse.abroad_claimed
  const autoLabel = formatAutoRestart(pulse.auto_restart_interval_minutes, t)
  const [speedOpen, setSpeedOpen] = useState(false)
  const [speedFocus, setSpeedFocus] = useState(0)
  const showSpeed = speedOpen || pathPingLoading
  const openSpeedTest = () => {
    setSpeedOpen(true)
    setSpeedFocus(n => n + 1)
  }

  return (
    <Card
      className={cn(
        'group relative overflow-hidden border-white/10 bg-card/55 backdrop-blur-xl transition-all duration-300 hover:-translate-y-0.5 hover:border-primary/25 hover:shadow-[0_16px_48px_-20px_rgba(16,185,129,0.35)]',
        isRunning && 'border-emerald-500/30',
        bothAgents && !isRunning && 'border-amber-500/30',
      )}
    >
      <div
        className={cn(
          'pointer-events-none absolute inset-x-0 top-0 h-1',
          isRunning && 'bg-gradient-to-r from-emerald-500 via-teal-400 to-emerald-500',
          pulse.status === 'partial' && 'bg-gradient-to-r from-amber-400 to-orange-400',
          pulse.status === 'pending_claim' && 'bg-gradient-to-r from-teal-400 to-sky-400',
          (pulse.status === 'error' || pulse.status === 'unhealthy') && 'bg-gradient-to-r from-red-500 to-orange-500',
          pulse.status === 'stopped' && 'bg-muted-foreground/30',
        )}
      />

      <div className="space-y-4 p-5 pt-6 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <div
                className={cn(
                  'flex size-8 items-center justify-center rounded-lg',
                  isRunning ? 'bg-emerald-500/15 text-emerald-500' : 'bg-primary/10 text-primary',
                )}
              >
                <Zap className={cn('size-4', isRunning && 'animate-pulse')} />
              </div>
              <h3 className="truncate text-base font-semibold tracking-tight" dir="ltr">
                {pulse.name}
              </h3>
              <Badge variant="outline" className={cn('h-6 text-[11px] capitalize', statusTone[pulse.status])}>
                {t(`hpxPulse.status.${pulse.status}`, { defaultValue: pulse.status })}
              </Badge>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="secondary" className="h-5 rounded-md px-1.5 text-[10px] font-medium tracking-wide uppercase">
                {modeLabel(pulse.tunnel_mode, t)}
              </Badge>
              <Badge variant="secondary" className="h-5 rounded-md px-1.5 text-[10px] font-medium tracking-wide uppercase">
                {carrierLabel(pulse.carrier, t)}
              </Badge>
              <span className="text-muted-foreground text-[11px]">
                {pulse.tunnel_mode.startsWith('reverse_') ? 'HPX Reverse' : 'HPX Direct'} · {pulse.preset}
                {pulse.profile_id?.includes('mtu') ? ' · Safe/MTU' : ''}
              </span>
              {autoLabel && (
                <Badge
                  variant="outline"
                  className="h-5 gap-1 rounded-md border-sky-500/30 bg-sky-500/10 px-1.5 text-[10px] text-sky-700 dark:text-sky-400"
                >
                  <Timer className="size-3" />
                  {autoLabel}
                </Badge>
              )}
              {pulse.auto_failover && (
                <Badge variant="outline" className="h-5 rounded-md border-violet-500/30 bg-violet-500/10 px-1.5 text-[10px] text-violet-700 dark:text-violet-300">
                  {t('hpxPulse.failoverEnabled', { defaultValue: 'Failover' })}
                  {pulse.backup_pulse_id ? ` → #${pulse.backup_pulse_id}` : ''}
                </Badge>
              )}
              {pulse.failover_active && (
                <Badge variant="outline" className="h-5 rounded-md border-orange-500/40 bg-orange-500/10 px-1.5 text-[10px] text-orange-700 dark:text-orange-300">
                  {t('hpxPulse.failoverActive', { defaultValue: 'On backup path' })}
                </Badge>
              )}
              {pulse.last_heal_action && (
                <Badge variant="outline" className="h-5 rounded-md px-1.5 text-[10px]">
                  {t('hpxPulse.lastHeal', { defaultValue: 'Heal' })}: {pulse.last_heal_action}
                </Badge>
              )}
            </div>
          </div>

          <div className="flex flex-wrap gap-1">
            {(canUpdate || pulse.path_ping) && (
              <Button
                size="sm"
                className="h-8 gap-1.5 font-semibold"
                onClick={openSpeedTest}
                disabled={pathPingLoading && !showSpeed}
              >
                <Rocket className={cn('size-3.5', pathPingLoading && 'animate-pulse')} />
                {t('hpxPulse.speedTest.button', { defaultValue: 'Speed test' })}
              </Button>
            )}
            <Button size="sm" variant="outline" className="h-8 gap-1.5" onClick={onDiagnose} disabled={diagnoseLoading || fixLoading}>
              <Stethoscope className={cn('size-3.5', diagnoseLoading && 'animate-pulse')} />
              {t('hpxPulse.runDiagnose', { defaultValue: 'Run Diagnose' })}
            </Button>
            {canUpdate && (
              <Button
                size="sm"
                variant="outline"
                className="h-8 gap-1.5 border-emerald-500/30 bg-emerald-500/5 hover:bg-emerald-500/10"
                onClick={onFix}
                disabled={fixLoading || diagnoseLoading}
              >
                <Wrench className={cn('size-3.5', fixLoading && 'animate-spin')} />
                {t('hpxPulse.applyFix', { defaultValue: 'Fix' })}
              </Button>
            )}
            {canUpdate && (pulse.iran_claimed || pulse.abroad_claimed) && (
              <Button size="sm" variant="outline" className="h-8 gap-1.5" onClick={onSync} disabled={syncLoading}>
                <RefreshCw className={cn('size-3.5', syncLoading && 'animate-spin')} />
                {t('hpxPulse.sync', { defaultValue: 'Sync' })}
              </Button>
            )}
            {canUpdate && <AutoSyncControl pulse={pulse} disabled={syncLoading} onSave={onAutoSync} />}
            {canUpdate && (
              <Button size="sm" variant="outline" className="h-8 gap-1.5" onClick={onEdit}>
                <Pencil className="size-3.5" />
                {t('edit', { defaultValue: 'Edit' })}
              </Button>
            )}
            {canUpdate && (
              <Button size="sm" variant="outline" className="h-8 gap-1.5" onClick={onRegenerate}>
                <KeyRound className="size-3.5" />
                {t('hpxPulse.regenerate', { defaultValue: 'Tokens' })}
              </Button>
            )}
            {canDelete && (
              <Button
                size="sm"
                variant="ghost"
                className="text-destructive hover:bg-destructive/10 h-8 w-8 p-0"
                title={t('delete', { defaultValue: 'Delete' })}
                onClick={onDelete}
              >
                <Trash2 className="size-3.5" />
              </Button>
            )}
          </div>
        </div>

        <div className="relative grid gap-2 sm:grid-cols-[1fr_auto_1fr_auto] sm:items-center">
          <AgentCell
            label={t('hpxPulse.iranAgent', { defaultValue: 'Iran agent' })}
            presence={agentPresence(pulse.iran_claimed, pulse.iran_agent_online, pulse.iran_agent_last_seen)}
            host={pulse.iran_agent_host}
            t={t}
          />
          <div className="text-muted-foreground hidden items-center gap-1 sm:flex">
            <span className="bg-border h-px w-3" />
            <Zap className={cn('size-3.5', isRunning && 'text-emerald-500')} />
            <span className="bg-border h-px w-3" />
          </div>
          <AgentCell
            label={t('hpxPulse.abroadAgent', { defaultValue: 'Abroad agent' })}
            presence={agentPresence(pulse.abroad_claimed, pulse.abroad_agent_online, pulse.abroad_agent_last_seen)}
            host={pulse.abroad_agent_host}
            t={t}
          />
          <div
            className={cn(
              'relative overflow-hidden rounded-xl border px-3 py-2.5 sm:min-w-28',
              pulse.latency_ms != null && pulse.status === 'running'
                ? 'border-emerald-500/30 bg-gradient-to-br from-emerald-500/10 to-transparent'
                : pulse.status === 'unhealthy'
                  ? 'border-orange-500/30 bg-orange-500/5'
                  : 'border-border/70 bg-muted/30',
            )}
          >
            <div className="text-muted-foreground flex items-center gap-1.5 text-[11px] font-medium tracking-wide uppercase">
              <Activity className={cn('size-3', pulse.latency_ms != null && 'animate-pulse')} />
              {t('hpxPulse.ping', { defaultValue: 'Ping' })}
              {pulse.latency_ms != null && (
                <span className="rounded bg-emerald-500/15 px-1 text-[9px] text-emerald-600 dark:text-emerald-400">
                  {t('hpxPulse.live', { defaultValue: 'live' })}
                </span>
              )}
            </div>
            <p
              className={cn(
                'mt-1 text-sm font-semibold tabular-nums',
                pulse.latency_ms != null && pulse.status === 'running' && 'text-emerald-700 dark:text-emerald-400',
                pulse.status === 'unhealthy' && 'text-orange-600 dark:text-orange-400',
              )}
              dir="ltr"
            >
              {pulse.latency_ms != null ? `${pulse.latency_ms.toFixed(1)} ms` : '—'}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t pt-3 text-xs">
          <span className="text-muted-foreground">
            {t('hpxPulse.tunnelPort', { defaultValue: 'Tunnel port' })}:{' '}
            <span className="text-foreground font-mono font-medium" dir="ltr">
              {pulse.control_port}
            </span>
          </span>
          {pulse.port_forwards?.length ? (
            <span className="text-muted-foreground">
              {t('hpxPulse.portForwards', { defaultValue: 'Port forwards' })}:{' '}
              <span className="text-foreground font-mono font-medium" dir="ltr">
                {pulse.port_forwards.join(', ')}
              </span>
            </span>
          ) : null}
          <span className="text-muted-foreground inline-flex items-center gap-2" dir="ltr" title={t('hpxPulse.trafficHint', { defaultValue: 'Lifetime lifetime usage from Pulse agents' })}>
            <span className="inline-flex items-center gap-1">
              <ArrowUpFromLine className="size-3 opacity-70" />
              <span className="text-foreground font-mono font-medium">{formatBytes(Number(pulse.bytes_up ?? 0))}</span>
            </span>
            <span className="text-border">·</span>
            <span className="inline-flex items-center gap-1">
              <ArrowDownToLine className="size-3 opacity-70" />
              <span className="text-foreground font-mono font-medium">{formatBytes(Number(pulse.bytes_down ?? 0))}</span>
            </span>
          </span>
        </div>

        {(top || pulse.message) && (
          <div className="space-y-1">
            {top && <p className="text-foreground/80 text-xs">{fa ? top.title_fa : top.title}</p>}
            {pulse.message && <p className="text-muted-foreground text-xs leading-relaxed">{pulse.message}</p>}
          </div>
        )}

        {canUpdate ? (
          showSpeed ? (
            <PathPingPanel
              pulse={pulse}
              disabled={!canUpdate}
              loading={pathPingLoading}
              onRun={onPathPing}
              onClose={() => setSpeedOpen(false)}
              focusSignal={speedFocus}
            />
          ) : pulse.path_ping ? (
            <button
              type="button"
              onClick={openSpeedTest}
              className="text-muted-foreground hover:text-foreground flex w-full items-center justify-between gap-2 rounded-lg border border-dashed px-3 py-2 text-start text-xs transition-colors"
            >
              <span className="flex items-center gap-1.5">
                <Rocket className="size-3.5" />
                {t('hpxPulse.speedTest.lastResult', { defaultValue: 'Last speed test' })}
              </span>
              <span className="font-mono tabular-nums" dir="ltr">
                {pulse.path_ping.avg_ms != null ? `${pulse.path_ping.avg_ms.toFixed(1)} ms` : '—'}
                {pulse.path_ping.loss_pct != null ? ` · ${pulse.path_ping.loss_pct.toFixed(0)}%` : ''}
              </span>
            </button>
          ) : null
        ) : pulse.path_ping ? (
          <PathPingPanel pulse={pulse} canRun={false} loading={false} onRun={async () => {}} />
        ) : null}
      </div>
    </Card>
  )
}

export default function HpxPulseList() {
  const { t } = useTranslation()
  const { admin } = useAdmin()
  const canCreate = hasPermission(admin, 'hpx_pulse', 'create')
  const canUpdate = hasPermission(admin, 'hpx_pulse', 'update')
  const canDelete = hasPermission(admin, 'hpx_pulse', 'delete')
  const { data, isLoading, isError, error, refetch } = useGetHpxPulses({ limit: 50, offset: 0 })
  const deleteMutation = useDeleteHpxPulse()
  const regenMutation = useRegeneratePulseTokens()
  const syncMutation = useSyncHpxPulse()
  const diagnoseMutation = useDiagnoseHpxPulse()
  const fixMutation = useFixHpxPulse()
  const pathPingMutation = usePathPingHpxPulse()
  const updateMutation = useUpdateHpxPulse()
  const [wizardOpen, setWizardOpen] = useState(false)
  const [editingPulse, setEditingPulse] = useState<HpxPulseResponse | null>(null)
  const [joinCommands, setJoinCommands] = useState<JoinCommandSet | null>(null)
  const [syncingId, setSyncingId] = useState<number | null>(null)
  const [diagnosingId, setDiagnosingId] = useState<number | null>(null)
  const [fixingId, setFixingId] = useState<number | null>(null)
  const [fixConfirmPulse, setFixConfirmPulse] = useState<HpxPulseResponse | null>(null)
  const [pathPingId, setPathPingId] = useState<number | null>(null)
  const [diagResult, setDiagResult] = useState<HpxPulseDiagnoseResponse | null>(null)
  const [diagResultMode, setDiagResultMode] = useState<'diagnose' | 'fix'>('diagnose')

  useEffect(() => {
    const handler = () => {
      setEditingPulse(null)
      setWizardOpen(true)
    }
    window.addEventListener('openHpxPulseDialog', handler)
    return () => window.removeEventListener('openHpxPulseDialog', handler)
  }, [])

  const copy = async (text: string) => {
    await navigator.clipboard.writeText(text)
    toast.success(t('copied', { defaultValue: 'Copied' }))
  }

  const panelOrigin = typeof window !== 'undefined' ? window.location.origin : 'https://YOUR_DOMAIN'
  const setPanelUrlCmd = `sudo hpx-pulse-agent set-panel-url ${panelOrigin}`
  const silentAgents = (data?.pulses ?? []).some(pulse => {
    const iran = agentPresence(pulse.iran_claimed, pulse.iran_agent_online, pulse.iran_agent_last_seen)
    const abroad = agentPresence(pulse.abroad_claimed, pulse.abroad_agent_online, pulse.abroad_agent_last_seen)
    return iran === 'silent' || abroad === 'silent' || pulse.status === 'unhealthy'
  })

  return (
    <div className="space-y-5 pt-1">
      {isError && (
        <Card className="border-destructive/40 bg-destructive/5 space-y-1 p-4 text-sm">
          <p className="text-destructive font-medium">
            {t('hpxPulse.loadError', { defaultValue: 'Could not load Pulse tunnels from panel API' })}
          </p>
          <p className="text-muted-foreground text-xs">
            {t('hpxPulse.loadErrorHint', {
              defaultValue: 'Update panel, run DB migration (alembic upgrade head), and check hpx_pulse permissions.',
            })}
          </p>
          {(error as Error)?.message && (
            <p className="text-muted-foreground font-mono text-[11px]">{(error as Error).message}</p>
          )}
        </Card>
      )}

      {silentAgents && (
        <Card className="space-y-2 border-amber-500/35 bg-amber-500/10 p-4 text-sm">
          <p className="font-medium text-amber-800 dark:text-amber-300">
            {t('hpxPulse.stalePanelUrlTitle', {
              defaultValue: 'Agents claimed but silent — usually an old panel domain',
            })}
          </p>
          <p className="text-muted-foreground text-xs leading-relaxed">
            {t('hpxPulse.stalePanelUrlHint', {
              defaultValue:
                'Tunnel may still be up. On each Iran/Abroad VPS run this once (no :8000 if panel is on 443), then wait ~10s:',
            })}
          </p>
          <pre className="bg-background/70 overflow-x-auto rounded-lg border border-dashed p-3 font-mono text-[11px] leading-relaxed" dir="ltr">
            {setPanelUrlCmd}
          </pre>
          <Button size="sm" variant="secondary" className="h-8 cursor-pointer gap-1.5" onClick={() => copy(setPanelUrlCmd)}>
            <Copy className="size-3" />
            {t('copy', { defaultValue: 'Copy' })}
          </Button>
        </Card>
      )}

      {joinCommands && (
        <Card className="space-y-3 border-sky-500/20 bg-gradient-to-br from-sky-500/5 to-transparent p-4 text-xs">
          {joinCommands.warning && (
            <div
              role="alert"
              className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-[12px] font-medium leading-relaxed text-amber-700 dark:text-amber-300"
            >
              {joinCommands.warning}
            </div>
          )}
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-semibold">{t('hpxPulse.installCommands', { defaultValue: 'Install commands' })}</p>
              {joinCommands.pulseName && (
                <Badge variant="secondary" className="font-mono text-[11px]" dir="ltr">
                  {joinCommands.pulseName}
                  {joinCommands.controlPort ? ` · :${joinCommands.controlPort}` : ''}
                  {joinCommands.portForwards?.length ? ` · ${joinCommands.portForwards.join(', ')}` : ''}
                </Badge>
              )}
            </div>
            <p className="text-muted-foreground mt-1 text-[11px] leading-relaxed">
              {t('hpxPulse.panelUrlWarning', {
                defaultValue:
                  'Copy each command once. Tokens are single-use — if claim returns 401, press Tokens again for a fresh pair.',
              })}
            </p>
            <p className="text-muted-foreground mt-1 text-[11px] leading-relaxed">
              {t('hpxPulse.iranTlsHint', {
                defaultValue:
                  'Iran: use the recommended domain command first. If TLS resets from Iran, use the IP + --insecure alternative.',
              })}
            </p>
          </div>
          {(joinCommands.iranToken || joinCommands.abroadToken) && (
            <div className="grid gap-2 sm:grid-cols-2">
              {joinCommands.iranToken ? (
                <div className="space-y-1.5">
                  <p className="text-[10px] font-medium uppercase tracking-wide text-sky-600 dark:text-sky-400">
                    {t('hpxPulse.iranJoinToken', { defaultValue: 'Iran join token' })}
                  </p>
                  <pre className="bg-muted/80 overflow-x-auto rounded-lg border p-2 font-mono text-[11px]" dir="ltr">
                    {joinCommands.iranToken}
                  </pre>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-8 cursor-pointer gap-1.5"
                    onClick={() => copy(joinCommands.iranToken!, 'Iran token')}
                  >
                    <Copy className="size-3" />
                    {t('copy', { defaultValue: 'Copy' })}
                  </Button>
                </div>
              ) : null}
              {joinCommands.abroadToken ? (
                <div className="space-y-1.5">
                  <p className="text-[10px] font-medium uppercase tracking-wide text-sky-600 dark:text-sky-400">
                    {t('hpxPulse.abroadJoinToken', { defaultValue: 'Abroad join token' })}
                  </p>
                  <pre className="bg-muted/80 overflow-x-auto rounded-lg border p-2 font-mono text-[11px]" dir="ltr">
                    {joinCommands.abroadToken}
                  </pre>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-8 cursor-pointer gap-1.5"
                    onClick={() => copy(joinCommands.abroadToken!, 'Abroad token')}
                  >
                    <Copy className="size-3" />
                    {t('copy', { defaultValue: 'Copy' })}
                  </Button>
                </div>
              ) : null}
            </div>
          )}
          {joinCommands.iran && (
            <JoinCommandBlock
              label="Iran"
              primary={joinCommands.iran}
              alt={joinCommands.iranAlt}
              primaryHint={t('hpxPulse.joinCommandIranDomain', {
                defaultValue: 'Recommended — domain',
              })}
              altHint={t('hpxPulse.joinCommandIranTls', {
                defaultValue: 'Alternative — IP + --insecure (if domain TLS/SNI is filtered)',
              })}
              onCopy={copy}
              t={t}
            />
          )}
          {joinCommands.abroad && (
            <JoinCommandBlock
              label="Abroad"
              primary={joinCommands.abroad}
              alt={joinCommands.abroadAlt}
              primaryHint={t('hpxPulse.joinCommandPrimaryPanel', { defaultValue: 'Recommended (panel URL)' })}
              altHint={t('hpxPulse.joinCommandPrimaryGithub', { defaultValue: 'Alternative (GitHub)' })}
              onCopy={copy}
              t={t}
            />
          )}
        </Card>
      )}

      {isLoading ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-52 w-full rounded-xl" />
          <Skeleton className="h-52 w-full rounded-xl" />
        </div>
      ) : isError ? null : (data?.pulses?.length ?? 0) === 0 ? (
        <Card className="flex flex-col items-center justify-center gap-3 border-dashed p-12 text-center">
          <div className="bg-primary/10 text-primary flex size-12 items-center justify-center rounded-2xl">
            <Zap className="size-6" />
          </div>
          <div className="space-y-1">
            <p className="font-medium">{t('hpxPulse.emptyTitle', { defaultValue: 'No Pulse tunnels yet' })}</p>
            <p className="text-muted-foreground max-w-sm text-sm">
              {t('hpxPulse.empty', { defaultValue: 'Create one with the advisor wizard to deploy Iran + abroad agents.' })}
            </p>
          </div>
          {canCreate && (
            <Button
              size="sm"
              className="mt-1 gap-1.5"
              onClick={() => {
                setEditingPulse(null)
                setWizardOpen(true)
              }}
            >
              <Plus className="size-3.5" />
              {t('hpxPulse.add', { defaultValue: 'New Pulse' })}
            </Button>
          )}
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {data!.pulses.map(pulse => (
            <PulseCard
              key={pulse.id}
              pulse={pulse}
              canUpdate={canUpdate}
              canDelete={canDelete}
              syncLoading={syncingId === pulse.id}
              diagnoseLoading={diagnosingId === pulse.id}
              fixLoading={fixingId === pulse.id}
              pathPingLoading={pathPingId === pulse.id || pulse.path_ping?.status === 'queued'}
              onEdit={() => {
                setEditingPulse(pulse)
                setWizardOpen(true)
              }}
              onDiagnose={async () => {
                setDiagnosingId(pulse.id)
                try {
                  const res = await diagnoseMutation.mutateAsync(pulse.id)
                  setDiagResultMode('diagnose')
                  setDiagResult(res)
                  if (res.probe_queued) {
                    toast.message(
                      res.hint ??
                        t('hpxPulse.diagnoseQueued', {
                          defaultValue: 'Deep probes queued — wait ~20s and run diagnose again',
                        }),
                    )
                  } else if (res.fail > 0) {
                    toast.error(res.headline)
                  } else if (res.warn > 0) {
                    toast.message(res.headline)
                  } else {
                    toast.success(res.headline)
                  }
                } catch (e) {
                  toast.error((e as Error)?.message ?? t('error', { defaultValue: 'Error' }))
                } finally {
                  setDiagnosingId(null)
                }
              }}
              onFix={() => setFixConfirmPulse(pulse)}
              onPathPing={async opts => {
                setPathPingId(pulse.id)
                try {
                  const res = await pathPingMutation.mutateAsync({ id: pulse.id, data: opts })
                  if (res.queued) {
                    toast.message(res.hint ?? t('hpxPulse.pathPingQueuedToast', { defaultValue: 'Path ping queued' }))
                  } else {
                    toast.error(res.hint ?? t('hpxPulse.pathPingNoAgent', { defaultValue: 'No agent joined' }))
                  }
                } catch (e) {
                  toast.error((e as Error)?.message ?? t('error', { defaultValue: 'Error' }))
                } finally {
                  setPathPingId(null)
                }
              }}
              onSync={async () => {
                setSyncingId(pulse.id)
                try {
                  const res = await syncMutation.mutateAsync(pulse.id)
                  toast.success(res.message ?? t('hpxPulse.syncSuccess', { defaultValue: 'Sync queued' }))
                } catch (e) {
                  toast.error((e as Error)?.message ?? t('error', { defaultValue: 'Error' }))
                } finally {
                  setSyncingId(null)
                }
              }}
              onAutoSync={async minutes => {
                try {
                  await updateMutation.mutateAsync({
                    id: pulse.id,
                    data: { auto_restart_interval_minutes: minutes },
                  })
                  toast.success(
                    minutes > 0
                      ? t('hpxPulse.autoSyncSaved', {
                          defaultValue: 'Auto sync enabled every {{minutes}} minutes',
                          minutes,
                        })
                      : t('hpxPulse.autoSyncDisabledSuccess', { defaultValue: 'Auto sync disabled' }),
                  )
                } catch (e) {
                  toast.error((e as Error)?.message ?? t('error', { defaultValue: 'Error' }))
                  throw e
                }
              }}
              onDelete={
                canDelete
                  ? async () => {
                      await deleteMutation.mutateAsync(pulse.id)
                      toast.success(t('deleted', { defaultValue: 'Deleted' }))
                    }
                  : () => {}
              }
              onRegenerate={async () => {
                const res = await regenMutation.mutateAsync(pulse.id)
                setJoinCommands({
                  pulseName: res.pulse?.name ?? pulse.name,
                  controlPort: res.pulse?.control_port ?? pulse.control_port,
                  portForwards: res.pulse?.port_forwards ?? pulse.port_forwards,
                  warning: pulse.iran_claimed || pulse.abroad_claimed
                    ? t('hpxPulse.rejoinWarning', {
                        defaultValue:
                          'Config changed — the running tunnel is disconnecting. Run the new join commands below on both servers (old tokens no longer work).',
                      })
                    : undefined,
                  iranToken: res.iran_join_token ?? undefined,
                  abroadToken: res.abroad_join_token ?? undefined,
                  iran: res.iran_join_command ?? undefined,
                  iranAlt: res.iran_join_command_alt ?? undefined,
                  abroad: res.abroad_join_command ?? undefined,
                  abroadAlt: res.abroad_join_command_alt ?? undefined,
                })
              }}
            />
          ))}
        </div>
      )}

      <HpxPulseWizard
        open={wizardOpen}
        onOpenChange={open => {
          setWizardOpen(open)
          if (!open) setEditingPulse(null)
        }}
        editingPulse={editingPulse ? (data?.pulses?.find(p => p.id === editingPulse.id) ?? editingPulse) : null}
        onCreated={res => {
          setJoinCommands({
            pulseName: res.pulse?.name,
            controlPort: res.pulse?.control_port,
            portForwards: res.pulse?.port_forwards,
            iranToken: res.iran_join_token ?? undefined,
            abroadToken: res.abroad_join_token ?? undefined,
            iran: res.iran_join_command ?? undefined,
            iranAlt: res.iran_join_command_alt ?? undefined,
            abroad: res.abroad_join_command ?? undefined,
            abroadAlt: res.abroad_join_command_alt ?? undefined,
          })
          refetch()
        }}
        onUpdated={res => {
          // Tunnel-affecting edit: agents were told to leave and must rejoin with the new tokens.
          if (res.iran_join_command || res.abroad_join_command) {
            setJoinCommands({
              pulseName: res.pulse?.name,
              controlPort: res.pulse?.control_port,
              portForwards: res.pulse?.port_forwards,
              warning: t('hpxPulse.rejoinWarning', {
                defaultValue:
                  'Config changed — the running tunnel is disconnecting. Run the new join commands below on both servers (old tokens no longer work).',
              }),
              iranToken: res.iran_join_token ?? undefined,
              abroadToken: res.abroad_join_token ?? undefined,
              iran: res.iran_join_command ?? undefined,
              iranAlt: res.iran_join_command_alt ?? undefined,
              abroad: res.abroad_join_command ?? undefined,
              abroadAlt: res.abroad_join_command_alt ?? undefined,
            })
          }
          // Always re-read from the DB so the list never shows stale IPs/ports.
          refetch()
        }}
      />

      <AlertDialog open={!!fixConfirmPulse} onOpenChange={open => !open && setFixConfirmPulse(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('hpxPulse.fixConfirmTitle', { defaultValue: 'Apply Pulse fix?' })}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('hpxPulse.fixConfirmBody', {
                defaultValue:
                  'This may rewrite Host addresses to Iran IP, upgrade to TCP Extreme, and run agent autofix (firewall, MSS, orphans, Xray). Run Diagnose first if you only want a read-only report.',
                name: fixConfirmPulse?.name ?? '',
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t('cancel', { defaultValue: 'Cancel' })}</AlertDialogCancel>
            <AlertDialogAction
              className="bg-emerald-600 hover:bg-emerald-700"
              onClick={async () => {
                const pulse = fixConfirmPulse
                setFixConfirmPulse(null)
                if (!pulse) return
                setFixingId(pulse.id)
                try {
                  const res = await fixMutation.mutateAsync(pulse.id)
                  setDiagResultMode('fix')
                  setDiagResult(res)
                  toast.success(
                    res.hint ??
                      t('hpxPulse.fixQueued', {
                        defaultValue: 'Autofix queued — wait ~20s then run diagnose for updated report',
                      }),
                  )
                } catch (e) {
                  toast.error((e as Error)?.message ?? t('error', { defaultValue: 'Error' }))
                } finally {
                  setFixingId(null)
                }
              }}
            >
              {t('hpxPulse.applyFix', { defaultValue: 'Fix' })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <Dialog open={!!diagResult} onOpenChange={open => !open && setDiagResult(null)}>
        <DialogContent className="max-h-[85dvh] max-w-lg overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              {diagResultMode === 'fix' ? <Wrench className="size-4" /> : <Stethoscope className="size-4" />}
              {diagResultMode === 'fix'
                ? t('hpxPulse.fixResultTitle', { defaultValue: 'Pulse fix' })
                : t('hpxPulse.diagnoseTitle', { defaultValue: 'Pulse diagnose' })}
              {diagResult ? ` · ${diagResult.name}` : ''}
            </DialogTitle>
            <DialogDescription>
              {diagResult?.headline}
              {diagResult?.engine_pin ? ` · engine pin v${diagResult.engine_pin}` : ''}
            </DialogDescription>
          </DialogHeader>
          {diagResult && (
            <div className="space-y-3">
              {diagResult.hint ? (
                <p className="border-amber-500/30 bg-amber-500/5 rounded-lg border p-3 text-xs leading-relaxed text-amber-800 dark:text-amber-300">
                  {diagResult.hint}
                </p>
              ) : null}
              <div className="flex flex-wrap gap-2 text-[11px]">
                <Badge variant="outline" className="border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400">
                  ok {diagResult.ok}
                </Badge>
                <Badge variant="outline" className="border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-400">
                  warn {diagResult.warn}
                </Badge>
                <Badge variant="outline" className="border-destructive/30 bg-destructive/10 text-destructive">
                  fail {diagResult.fail}
                </Badge>
                {diagResult.probe_queued ? (
                  <Badge variant="outline" className="text-muted-foreground">
                    probe queued
                  </Badge>
                ) : null}
              </div>
              {diagResult.primary_fix ? (
                <p className="border-primary/30 bg-primary/5 rounded-lg border p-3 text-sm leading-relaxed">
                  <span className="text-muted-foreground text-[10px] font-semibold tracking-wide uppercase">Fix · </span>
                  {diagResult.primary_fix}
                </p>
              ) : null}
              <ul className="space-y-2">
                {diagResult.checks.map((c, i) => (
                  <li key={`${c.name}-${i}`} className="rounded-lg border p-3 text-sm">
                    <div className="text-muted-foreground mb-1 text-[10px] tracking-wide uppercase">{c.group}</div>
                    <div className="flex items-start justify-between gap-2">
                      <span className="font-medium">{c.name}</span>
                      <Badge
                        variant="outline"
                        className={cn(
                          'h-5 shrink-0 text-[10px] uppercase',
                          c.level === 'ok' && 'border-emerald-500/30 text-emerald-700 dark:text-emerald-400',
                          c.level === 'warn' && 'border-amber-500/30 text-amber-700 dark:text-amber-400',
                          c.level === 'fail' && 'border-destructive/30 text-destructive',
                          c.level === 'info' && 'text-muted-foreground',
                        )}
                      >
                        {c.level}
                      </Badge>
                    </div>
                    <p className="text-muted-foreground mt-1 text-xs leading-relaxed" dir="ltr">
                      {c.detail}
                    </p>
                    {c.fix ? <p className="text-foreground/90 mt-1.5 text-xs leading-relaxed">{c.fix}</p> : null}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
