import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Gauge, Minus, Plus } from 'lucide-react'
import { toast } from 'sonner'
import { DecimalInput } from '@/components/common/decimal-input'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { LoaderButton } from '@/components/ui/loader-button'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { cn } from '@/lib/utils'
import { useAdjustAdminUsageById, type AdminDetails } from '@/service/api'
import { upsertAdminInAdminsCache } from '@/utils/adminsCache'
import { bytesToFormGigabytes, formatBytes, gbToBytes } from '@/utils/formatByte'

interface AdjustAdminUsageDialogProps {
  admin: AdminDetails | null
  isOpen: boolean
  onClose: () => void
}

const PRESET_GB_VALUES = [10, 50, 100, 250, 500] as const

export default function AdjustAdminUsageDialog({ admin, isOpen, onClose }: AdjustAdminUsageDialogProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const adjustMutation = useAdjustAdminUsageById()

  const [mode, setMode] = useState<'delta' | 'exact'>('delta')
  const [direction, setDirection] = useState<'add' | 'subtract'>('add')
  const [deltaGb, setDeltaGb] = useState<number | undefined>(undefined)
  const [exactGb, setExactGb] = useState<number | undefined>(undefined)

  useEffect(() => {
    if (!isOpen || !admin) return
    setMode('delta')
    setDirection('add')
    setDeltaGb(undefined)
    setExactGb(bytesToFormGigabytes(admin.used_traffic ?? 0))
  }, [isOpen, admin])

  const currentUsed = Math.max(0, admin?.used_traffic ?? 0)
  const dataLimit = admin?.data_limit && admin.data_limit > 0 ? admin.data_limit : null
  const currentRemaining = dataLimit != null ? Math.max(0, dataLimit - currentUsed) : null

  const deltaBytes = useMemo(() => {
    if (mode !== 'delta' || deltaGb == null || deltaGb <= 0) return 0
    const bytes = gbToBytes(deltaGb) ?? 0
    return direction === 'add' ? bytes : -bytes
  }, [deltaGb, direction, mode])

  const exactBytes = useMemo(() => {
    if (mode !== 'exact' || exactGb == null || exactGb < 0) return null
    return gbToBytes(exactGb) ?? 0
  }, [exactGb, mode])

  const projectedUsed = useMemo(() => {
    if (mode === 'delta') {
      return Math.max(0, currentUsed + deltaBytes)
    }
    return exactBytes ?? currentUsed
  }, [currentUsed, deltaBytes, exactBytes, mode])

  const projectedRemaining = dataLimit != null ? Math.max(0, dataLimit - projectedUsed) : null

  const hasValidChange = mode === 'delta' ? deltaBytes !== 0 : exactBytes !== null && exactBytes !== currentUsed

  const adminStatus = admin ? admin.status || (admin.is_disabled ? 'disabled' : 'active') : 'active'
  const willBecomeLimited = adminStatus !== 'disabled' && dataLimit != null && projectedUsed >= dataLimit && adminStatus !== 'limited'
  const willBecomeActive = adminStatus === 'limited' && (dataLimit == null || projectedUsed < dataLimit)

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!admin?.id || !hasValidChange) return

    try {
      const payload = mode === 'delta' ? { delta_bytes: deltaBytes } : { used_traffic: exactBytes ?? 0 }
      const updatedAdmin = await adjustMutation.mutateAsync({
        adminId: admin.id,
        data: payload,
      })
      upsertAdminInAdminsCache(queryClient, updatedAdmin, { allowInsert: true })
      queryClient.invalidateQueries({ queryKey: ['/api/admins'] })
      toast.success(t('success', { defaultValue: 'Success' }), {
        description: t('admins.adjustUsageSuccess', {
          name: admin.username,
          used: formatBytes(updatedAdmin.used_traffic ?? 0),
          defaultValue: 'Updated «{{name}}» used traffic to {{used}}',
        }),
      })
      onClose()
    } catch (error: any) {
      const detail = error?.data?.detail ?? error?.response?._data?.detail ?? error?.response?.data?.detail
      toast.error(t('error', { defaultValue: 'Error' }), {
        description:
          typeof detail === 'string' && detail.trim().length > 0
            ? detail
            : t('admins.adjustUsageFailed', {
                name: admin.username,
                defaultValue: 'Failed to adjust used traffic for «{{name}}»',
              }),
      })
    }
  }

  return (
    <Dialog open={isOpen} onOpenChange={open => !open && onClose()}>
      <DialogContent className="max-w-[480px]" onOpenAutoFocus={e => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Gauge className="h-5 w-5" />
            <span>{t('admins.adjustUsageTitle', { defaultValue: 'Adjust Admin Usage' })}</span>
            {admin && (
              <Badge variant="secondary" className="font-mono text-xs">
                {admin.username}
              </Badge>
            )}
          </DialogTitle>
          <DialogDescription>
            {t('admins.adjustUsageDescription', {
              defaultValue: 'Manually add, subtract, or set this admin’s consumed traffic (e.g. for external mother config usage).',
            })}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="bg-muted/40 grid grid-cols-3 gap-2 rounded-lg border p-3 text-center">
            <div>
              <p className="text-muted-foreground text-[11px]">{t('admins.usedTrafficLabel', { defaultValue: 'Used' })}</p>
              <p dir="ltr" className="text-sm font-semibold">
                {formatBytes(currentUsed)}
              </p>
            </div>
            <div>
              <p className="text-muted-foreground text-[11px]">{t('admins.limitLabel', { defaultValue: 'Limit' })}</p>
              <p dir="ltr" className="text-sm font-semibold">
                {dataLimit != null ? formatBytes(dataLimit) : '∞'}
              </p>
            </div>
            <div>
              <p className="text-muted-foreground text-[11px]">{t('admins.remainingLabel', { defaultValue: 'Remaining' })}</p>
              <p dir="ltr" className="text-sm font-semibold">
                {currentRemaining != null ? formatBytes(currentRemaining) : '∞'}
              </p>
            </div>
          </div>

          <Tabs value={mode} onValueChange={v => setMode(v as 'delta' | 'exact')}>
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="delta">{t('admins.adjustUsageModeDelta', { defaultValue: 'Add / Subtract (±)' })}</TabsTrigger>
              <TabsTrigger value="exact">{t('admins.adjustUsageModeExact', { defaultValue: 'Set exact used (=)' })}</TabsTrigger>
            </TabsList>
          </Tabs>

          {mode === 'delta' ? (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-2">
                <Button type="button" variant={direction === 'add' ? 'default' : 'outline'} size="sm" className="justify-center gap-1.5" onClick={() => setDirection('add')}>
                  <Plus className="h-3.5 w-3.5" />
                  <span>{t('admins.adjustUsageAdd', { defaultValue: 'Add to used' })}</span>
                </Button>
                <Button type="button" variant={direction === 'subtract' ? 'default' : 'outline'} size="sm" className="justify-center gap-1.5" onClick={() => setDirection('subtract')}>
                  <Minus className="h-3.5 w-3.5" />
                  <span>{t('admins.adjustUsageSubtract', { defaultValue: 'Subtract from used' })}</span>
                </Button>
              </div>

              <div className="relative">
                <DecimalInput placeholder="100" value={deltaGb ?? null} onValueChange={value => setDeltaGb(value)} emptyValue={undefined} className="pr-10" />
                <span className="text-muted-foreground pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-xs font-medium">{t('userDialog.gb', { defaultValue: 'GB' })}</span>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {PRESET_GB_VALUES.map(gb => (
                  <Button key={gb} type="button" size="sm" variant={deltaGb === gb ? 'secondary' : 'outline'} className="h-7 px-2.5 text-xs" dir="ltr" onClick={() => setDeltaGb(gb)}>
                    {direction === 'add' ? '+' : '-'}
                    {gb} GB
                  </Button>
                ))}
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <div className="relative">
                <DecimalInput placeholder="0" value={exactGb ?? null} zeroValue={0} keepZeroOnBlur onValueChange={value => setExactGb(value ?? 0)} emptyValue={0} className="pr-10" />
                <span className="text-muted-foreground pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-xs font-medium">{t('userDialog.gb', { defaultValue: 'GB' })}</span>
              </div>
              <p className="text-muted-foreground text-xs">
                {t('admins.adjustUsageExactHint', {
                  defaultValue: 'Set the exact total used traffic in GB for this admin.',
                })}
              </p>
            </div>
          )}

          <div className={cn('rounded-lg border p-3 text-xs', hasValidChange ? 'bg-muted/30' : 'bg-muted/15 opacity-75')}>
            <div className="flex items-center justify-between gap-2">
              <span className="text-muted-foreground">{t('admins.adjustUsagePreviewUsed', { defaultValue: 'New used traffic' })}</span>
              <span dir="ltr" className="flex items-center gap-1.5 font-medium">
                <span>{formatBytes(currentUsed)}</span>
                <ArrowRight className="text-muted-foreground h-3.5 w-3.5" />
                <span className="text-foreground font-semibold">{formatBytes(projectedUsed)}</span>
              </span>
            </div>
            {dataLimit != null && currentRemaining != null && projectedRemaining != null && (
              <div className="mt-1.5 flex items-center justify-between gap-2">
                <span className="text-muted-foreground">{t('admins.adjustUsagePreviewRemaining', { defaultValue: 'New remaining' })}</span>
                <span dir="ltr" className="flex items-center gap-1.5 font-medium">
                  <span>{formatBytes(currentRemaining)}</span>
                  <ArrowRight className="text-muted-foreground h-3.5 w-3.5" />
                  <span className="text-foreground font-semibold">{formatBytes(projectedRemaining)}</span>
                </span>
              </div>
            )}
            {willBecomeLimited && (
              <p className="mt-2 rounded bg-amber-500/10 px-2 py-1 text-[11px] font-medium text-amber-600 dark:text-amber-400">
                {t('admins.adjustUsageWillLimit', {
                  defaultValue: 'Reaching or exceeding the limit will change this admin’s status to Limited.',
                })}
              </p>
            )}
            {willBecomeActive && (
              <p className="mt-2 rounded bg-emerald-500/10 px-2 py-1 text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                {t('admins.adjustUsageWillActivate', {
                  defaultValue: 'Lowering usage below the limit will restore this admin’s status to Active.',
                })}
              </p>
            )}
          </div>

          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="outline" onClick={onClose}>
              {t('cancel')}
            </Button>
            <LoaderButton type="submit" disabled={!hasValidChange} isLoading={adjustMutation.isPending} loadingText={t('modifying')}>
              {t('admins.adjustUsageApply', { defaultValue: 'Apply Change' })}
            </LoaderButton>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
