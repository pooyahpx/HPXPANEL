import { Card } from '@/components/ui/card'
import { GroupResponse } from '@/service/api'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import type { ReactNode } from 'react'
import GroupActionsMenu from '@/features/groups/components/group-actions-menu'

interface GroupProps {
  group: GroupResponse
  onEdit: (group: GroupResponse) => void
  onToggleStatus: (group: GroupResponse) => Promise<void>
  canUpdate?: boolean
  canDelete?: boolean
  selectionControl?: ReactNode
  selected?: boolean
}

export default function Group({ group, onEdit, onToggleStatus, canUpdate = true, canDelete = true, selectionControl, selected = false }: GroupProps) {
  const { t } = useTranslation()

  return (
    <Card
      className={cn('group relative px-4 py-5 transition-colors', canUpdate && 'hover:bg-accent cursor-pointer', selected && 'border-primary/50 bg-accent/30')}
      onClick={() => {
        if (canUpdate) onEdit(group)
      }}
    >
      <div className="flex items-start gap-3">
        {selectionControl ? <div className="pt-1">{selectionControl}</div> : null}
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 items-center gap-2">
              <div className={cn('min-h-2 min-w-2 flex-shrink-0 rounded-full', group.is_disabled ? 'bg-red-500' : 'bg-green-500')} />
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <div className="min-w-0 truncate font-medium">{group.name}</div>
                <div className="text-muted-foreground flex-shrink-0 font-mono text-xs">({group.inbound_tags?.length || 0})</div>
              </div>
            </div>
            <div className="text-muted-foreground min-w-0 truncate text-sm">
              {t('admins.total.users')}: {group.total_users || 0}
            </div>
          </div>
          <GroupActionsMenu group={group} onEdit={onEdit} onToggleStatus={onToggleStatus} canUpdate={canUpdate} canDelete={canDelete} />
        </div>
      </div>
    </Card>
  )
}
