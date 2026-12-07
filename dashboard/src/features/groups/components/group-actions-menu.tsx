import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Button } from '@/components/ui/button'
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import { MoreVertical, Pencil, Power, PowerOff, Trash2, UserPlus } from 'lucide-react'
import { toast } from 'sonner'
import { queryClient } from '@/utils/query-client'
import { GroupResponse, useBulkAddGroupsToUsers, useRemoveGroup } from '@/service/api'
import useDirDetection from '@/hooks/use-dir-detection'
import { useAdmin } from '@/hooks/use-admin'
import { hasScopeAll } from '@/utils/rbac'
import { cn } from '@/lib/utils'

interface GroupActionsMenuProps {
  group: GroupResponse
  onEdit: (group: GroupResponse) => void
  onToggleStatus: (group: GroupResponse) => Promise<void>
  canUpdate?: boolean
  canDelete?: boolean
  className?: string
}

const DeleteAlertDialog = ({ group, isOpen, onClose, onConfirm }: { group: GroupResponse; isOpen: boolean; onClose: () => void; onConfirm: () => void }) => {
  const { t } = useTranslation()
  const dir = useDirDetection()

  return (
    <AlertDialog open={isOpen} onOpenChange={onClose}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t('group.deleteConfirmation')}</AlertDialogTitle>
          <AlertDialogDescription>
            <span dir={dir} dangerouslySetInnerHTML={{ __html: t('group.deleteConfirm', { name: group.name }) }} />
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel onClick={onClose}>{t('cancel')}</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={onConfirm}>
            {t('delete')}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

const AddAllUsersAlertDialog = ({ group, isOpen, onClose, onConfirm, isPending }: { group: GroupResponse; isOpen: boolean; onClose: () => void; onConfirm: () => void; isPending: boolean }) => {
  const { t } = useTranslation()
  const dir = useDirDetection()

  return (
    <AlertDialog open={isOpen} onOpenChange={onClose}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t('group.addToAllUsersTitle', { defaultValue: 'Add group to all users' })}</AlertDialogTitle>
          <AlertDialogDescription>
            <span
              dir={dir}
              dangerouslySetInnerHTML={{
                __html: t('group.addToAllUsersPrompt', {
                  name: group.name,
                  defaultValue: 'Are you sure you want to add group «{{name}}» to all users? Users that already belong to it are skipped.',
                }),
              }}
            />
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel onClick={onClose}>{t('cancel')}</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm} disabled={isPending}>
            {isPending ? t('applying', { defaultValue: 'Applying...' }) : t('confirm', { defaultValue: 'Confirm' })}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

export default function GroupActionsMenu({ group, onEdit, onToggleStatus, canUpdate = true, canDelete = true, className }: GroupActionsMenuProps) {
  const { t } = useTranslation()
  const dir = useDirDetection()
  const [isDeleteDialogOpen, setDeleteDialogOpen] = useState(false)
  const [isAddAllDialogOpen, setAddAllDialogOpen] = useState(false)
  const removeGroupMutation = useRemoveGroup()
  const addAllUsersMutation = useBulkAddGroupsToUsers()
  const { admin } = useAdmin()
  const canAddAllUsers = canUpdate && hasScopeAll(admin, 'users', 'update')

  const handleAddAllUsers = async () => {
    if (!canAddAllUsers) return

    try {
      await addAllUsersMutation.mutateAsync({
        data: {
          group_ids: [group.id],
        },
      })
      toast.success(t('success', { defaultValue: 'Success' }), {
        description: t('group.addToAllUsersSuccess', {
          name: group.name,
          defaultValue: 'Group «{{name}}» has been added to all users',
        }),
      })
      setAddAllDialogOpen(false)
      queryClient.invalidateQueries({ queryKey: ['/api/groups'] })
      queryClient.invalidateQueries({ queryKey: ['/api/users'] })
    } catch (error: unknown) {
      const detail = (error as { data?: { detail?: string } })?.data?.detail
      toast.error(t('error', { defaultValue: 'Error' }), {
        description: detail || t('group.addToAllUsersFailed', { defaultValue: 'Failed to add the group to all users' }),
      })
    }
  }

  const handleDeleteClick = (event: Event) => {
    event.stopPropagation()
    setDeleteDialogOpen(true)
  }

  const handleConfirmDelete = async () => {
    if (!canDelete) return

    try {
      await removeGroupMutation.mutateAsync({
        groupId: group.id,
      })
      toast.success(t('success', { defaultValue: 'Success' }), {
        description: t('group.deleteSuccess', {
          name: group.name,
          defaultValue: 'Group "{name}" has been deleted successfully',
        }),
      })
      setDeleteDialogOpen(false)
      queryClient.invalidateQueries({ queryKey: ['/api/groups'] })
    } catch {
      toast.error(t('error', { defaultValue: 'Error' }), {
        description: t('group.deleteFailed', {
          name: group.name,
          defaultValue: 'Failed to delete group "{name}"',
        }),
      })
    }
  }

  if (!canUpdate && !canDelete) return null

  return (
    <>
      <div className={className} onClick={e => e.stopPropagation()}>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="ghost" size="icon" className="h-7 w-7 sm:h-8 sm:w-8">
              <MoreVertical className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align={dir === 'rtl' ? 'start' : 'end'}>
            {canUpdate && (
              <>
                <DropdownMenuItem
                  onSelect={e => {
                    e.stopPropagation()
                    onEdit(group)
                  }}
                >
                  <Pencil className={cn('h-4 w-4 shrink-0', dir === 'rtl' ? 'ml-2' : 'mr-2')} />
                  <span className="min-w-0 truncate">{t('edit')}</span>
                </DropdownMenuItem>
                <DropdownMenuItem
                  onSelect={e => {
                    e.stopPropagation()
                    onToggleStatus(group)
                  }}
                >
                  {group.is_disabled ? <Power className={cn('h-4 w-4 shrink-0', dir === 'rtl' ? 'ml-2' : 'mr-2')} /> : <PowerOff className={cn('h-4 w-4 shrink-0', dir === 'rtl' ? 'ml-2' : 'mr-2')} />}
                  <span className="min-w-0 truncate">{group.is_disabled ? t('enable') : t('disable')}</span>
                </DropdownMenuItem>
                {canAddAllUsers && (
                  <DropdownMenuItem
                    onSelect={e => {
                      e.stopPropagation()
                      setAddAllDialogOpen(true)
                    }}
                  >
                    <UserPlus className={cn('h-4 w-4 shrink-0', dir === 'rtl' ? 'ml-2' : 'mr-2')} />
                    <span className="min-w-0 truncate">{t('group.addToAllUsers', { defaultValue: 'Add to all users' })}</span>
                  </DropdownMenuItem>
                )}
              </>
            )}
            {canUpdate && canDelete && <DropdownMenuSeparator />}
            {canDelete && (
              <DropdownMenuItem onSelect={handleDeleteClick} className="text-destructive">
                <Trash2 className={cn('h-4 w-4 shrink-0', dir === 'rtl' ? 'ml-2' : 'mr-2')} />
                <span className="min-w-0 truncate">{t('delete')}</span>
              </DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {canDelete && <DeleteAlertDialog group={group} isOpen={isDeleteDialogOpen} onClose={() => setDeleteDialogOpen(false)} onConfirm={handleConfirmDelete} />}
      {canAddAllUsers && (
        <AddAllUsersAlertDialog group={group} isOpen={isAddAllDialogOpen} onClose={() => setAddAllDialogOpen(false)} onConfirm={handleAddAllUsers} isPending={addAllUsersMutation.isPending} />
      )}
    </>
  )
}
