import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from '@/components/ui/form'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { LoaderButton } from '@/components/ui/loader-button'
import { useTranslation } from 'react-i18next'
import { UseFormReturn } from 'react-hook-form'
import { useCreateGroup, useModifyGroup, useGetInbounds, useGetUsersSimple, useBulkAddGroupsToUsers, getUsersSimple } from '@/service/api'
import { toast } from 'sonner'
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem } from '@/components/ui/command'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/checkbox'
import { Skeleton } from '@/components/ui/skeleton'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Loader2, Pencil, Search, UserPlus, Users, X, Group } from 'lucide-react'
import { cn } from '@/lib/utils'
import { queryClient } from '@/utils/query-client'
import useDynamicErrorHandler from '@/hooks/use-dynamic-errors.ts'
import { useDebouncedSearch } from '@/hooks/use-debounced-search'
import { useAdmin } from '@/hooks/use-admin'
import { hasPermission, hasScopeAll } from '@/utils/rbac'
import useDirDetection from '@/hooks/use-dir-detection'
import type { GroupFormValues } from '@/features/groups/forms/group-form'
import { useEffect, useState } from 'react'

interface GroupModalProps {
  isDialogOpen: boolean
  onOpenChange: (open: boolean) => void
  form: UseFormReturn<GroupFormValues>
  editingGroup: boolean
  editingGroupId?: number
}

type AssignMode = 'none' | 'all' | 'selected'

export default function GroupModal({ isDialogOpen, onOpenChange, form, editingGroup, editingGroupId }: GroupModalProps) {
  const { t } = useTranslation()
  const handleError = useDynamicErrorHandler()
  const addGroupMutation = useCreateGroup()
  const modifyGroupMutation = useModifyGroup()
  const bulkAddGroupsMutation = useBulkAddGroupsToUsers()
  const { admin } = useAdmin()
  const dir = useDirDetection()
  const { data: inbounds, isLoading: isLoadingInbounds } = useGetInbounds({
    query: {
      enabled: isDialogOpen,
    },
  })

  const [assignMode, setAssignMode] = useState<AssignMode>('none')
  const [selectedUserIds, setSelectedUserIds] = useState<number[]>([])
  const [isSelectingAllUsers, setIsSelectingAllUsers] = useState(false)
  const { search: userSearch, debouncedSearch: debouncedUserSearch, setSearch: setUserSearch } = useDebouncedSearch('', 300)

  const canReadUsers = hasPermission(admin, 'users', 'read_simple')
  const canAssignUsers = hasPermission(admin, 'groups', 'update') && canReadUsers
  const canAssignAllUsers = canAssignUsers && hasScopeAll(admin, 'users', 'update')
  const showUserPicker = canAssignUsers && assignMode === 'selected'

  const { data: usersData, isLoading: isLoadingUsers } = useGetUsersSimple(
    { limit: 50, offset: 0, search: debouncedUserSearch },
    {
      query: {
        enabled: isDialogOpen && showUserPicker,
      },
    },
  )

  const { data: usersCountData } = useGetUsersSimple(
    { limit: 1 },
    {
      query: {
        enabled: isDialogOpen && canAssignUsers,
      },
    },
  )

  useEffect(() => {
    if (isDialogOpen) return
    setAssignMode('none')
    setSelectedUserIds([])
    setUserSearch('')
  }, [isDialogOpen, setUserSearch])

  useEffect(() => {
    if (!isDialogOpen || isLoadingInbounds || !inbounds) return

    const currentTags = form.getValues('inbound_tags') || []
    const availableInbounds = new Set(inbounds)
    const validTags = currentTags.filter(tag => availableInbounds.has(tag))

    if (validTags.length === currentTags.length) return

    form.setValue('inbound_tags', validTags, {
      shouldDirty: false,
      shouldValidate: true,
    })
  }, [form, inbounds, isDialogOpen, isLoadingInbounds])

  const handleToggleUser = (userId: number, checked: boolean) => {
    setSelectedUserIds(prev => (checked ? [...prev, userId] : prev.filter(id => id !== userId)))
  }

  const handleSelectAllUsers = async () => {
    if (isSelectingAllUsers) return
    setIsSelectingAllUsers(true)
    try {
      const response = await getUsersSimple({ all: true, search: debouncedUserSearch })
      setSelectedUserIds(prev => Array.from(new Set([...prev, ...response.users.map(user => user.id)])))
    } catch {
      toast.error(t('error', { defaultValue: 'Error' }), {
        description: t('group.loadUsersFailed', { defaultValue: 'Failed to load users' }),
      })
    } finally {
      setIsSelectingAllUsers(false)
    }
  }

  const resetAssignment = () => {
    setAssignMode('none')
    setSelectedUserIds([])
    setUserSearch('')
  }

  const parseAffectedUsers = (response: unknown): number | null => {
    const detail = (response as { detail?: string } | undefined)?.detail
    const match = typeof detail === 'string' ? /on (\d+) users?/.exec(detail) : null
    return match ? Number(match[1]) : null
  }

  /** Adds the group to the users picked in the assignment section; returns the affected user count. */
  const applyAssignment = async (groupId: number): Promise<number> => {
    if (assignMode === 'none') return 0

    const response = await bulkAddGroupsMutation.mutateAsync({
      data: {
        group_ids: [groupId],
        users: assignMode === 'selected' ? selectedUserIds : [],
      },
    })

    return parseAffectedUsers(response) ?? (assignMode === 'selected' ? selectedUserIds.length : (usersCountData?.total ?? 0))
  }

  const onSubmit = async (values: GroupFormValues) => {
    try {
      if (assignMode === 'selected' && selectedUserIds.length === 0) {
        toast.error(t('error', { defaultValue: 'Error' }), {
          description: t('group.selectUsersRequired', { defaultValue: 'Select at least one user or change the assignment option' }),
        })
        return
      }

      if (editingGroup && editingGroupId) {
        await modifyGroupMutation.mutateAsync({
          groupId: editingGroupId,
          data: values,
        })

        let assignedUsersCount = 0
        try {
          assignedUsersCount = await applyAssignment(editingGroupId)
        } catch {
          queryClient.invalidateQueries({ queryKey: ['/api/groups'] })
          toast.warning(
            t('group.editSuccess', {
              name: values.name,
            }),
            {
              description: t('group.updateAssignFailed', {
                defaultValue: 'The group was updated, but adding users to it failed. You can retry from the group menu.',
              }),
            },
          )
          resetAssignment()
          onOpenChange(false)
          form.reset()
          return
        }

        if (assignedUsersCount > 0) {
          queryClient.invalidateQueries({ queryKey: ['/api/users'] })
        }
        queryClient.invalidateQueries({ queryKey: ['/api/groups'] })

        toast.success(
          assignedUsersCount > 0
            ? t('group.editSuccessWithUsers', {
                name: values.name,
                count: assignedUsersCount,
                defaultValue: 'Group «{{name}}» updated and added to {{count}} users',
              })
            : t('group.editSuccess', {
                name: values.name,
              }),
        )
      } else {
        const createdGroup = await addGroupMutation.mutateAsync({
          data: values,
        })

        let assignedUsersCount = 0
        let assignmentFailed = false
        if (assignMode !== 'none') {
          try {
            assignedUsersCount = await applyAssignment(createdGroup.id)
          } catch {
            assignmentFailed = true
          }
        }

        queryClient.invalidateQueries({ queryKey: ['/api/groups'] })
        if (assignedUsersCount > 0) {
          queryClient.invalidateQueries({ queryKey: ['/api/users'] })
        }

        if (assignmentFailed) {
          toast.warning(t('group.createSuccess', { name: values.name }), {
            description: t('group.assignUsersFailed', {
              defaultValue: 'The group was created, but adding users to it failed. You can add them later from the group menu.',
            }),
          })
        } else {
          toast.success(
            assignedUsersCount > 0
              ? t('group.createSuccessWithUsers', {
                  name: values.name,
                  count: assignedUsersCount,
                  defaultValue: 'Group «{{name}}» has been created and added to {{count}} users',
                })
              : t('group.createSuccess', {
                  name: values.name,
                }),
          )
        }
      }
      resetAssignment()
      onOpenChange(false)
      form.reset()
    } catch (error) {
      const fields = ['name', 'inbound_tags']
      handleError({ error, fields, form, contextKey: 'groups' })
    }
  }

  return (
    <Dialog open={isDialogOpen} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto" onOpenAutoFocus={e => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {editingGroup ? <Pencil className="h-5 w-5" /> : <Group className="h-5 w-5" />}
            <span>{editingGroup ? t('editGroup', { defaultValue: 'Edit Group' }) : t('createGroup')}</span>
          </DialogTitle>
          <DialogDescription className="sr-only">Modify the group settings below</DialogDescription>
        </DialogHeader>
        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
            <FormField
              control={form.control}
              name="name"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>{t('name')}</FormLabel>
                  <FormControl>
                    <Input isError={!!form.formState.errors.name} {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={form.control}
              name="inbound_tags"
              render={({ field }) => {
                const currentTags = field.value || []
                const allSelected = inbounds && inbounds.length > 0 && inbounds.every(inbound => currentTags.includes(inbound))
                const handleSelectAll = () => {
                  if (allSelected) {
                    field.onChange([])
                  } else {
                    field.onChange(inbounds || [])
                  }
                }
                return (
                  <FormItem>
                    <FormLabel>{t('inboundTags')}</FormLabel>
                    <div className="space-y-2">
                      {inbounds && inbounds.length > 0 && (
                        <div className="mb-2 flex justify-end">
                          <Button type="button" variant="ghost" size="sm" onClick={handleSelectAll} className="h-7 text-xs" disabled={isLoadingInbounds}>
                            {allSelected ? t('deselectAll') : t('selectAll')}
                          </Button>
                        </div>
                      )}
                      <Command className="mb-3 rounded-md border">
                        <CommandInput placeholder={t('searchInbounds')} disabled={isLoadingInbounds} />
                        {!isLoadingInbounds && <CommandEmpty>{t('noInboundsFound')}</CommandEmpty>}
                        <CommandGroup dir="ltr" className="max-h-40 overflow-auto">
                          {isLoadingInbounds ? (
                            <div className="space-y-2 px-2 py-3">
                              {Array.from({ length: 4 }).map((_, index) => (
                                <div key={index} className="flex items-center gap-2">
                                  <Skeleton className="h-4 w-4 rounded-sm" />
                                  <Skeleton className="h-4 w-full max-w-[220px]" />
                                </div>
                              ))}
                            </div>
                          ) : (
                            inbounds?.map(inbound => (
                              <CommandItem
                                key={inbound}
                                onSelect={() => {
                                  const newTags = currentTags.includes(inbound) ? currentTags.filter(tag => tag !== inbound) : [...currentTags, inbound]
                                  field.onChange(newTags)
                                }}
                              >
                                <div className={cn('mr-2 h-4 w-4 rounded-sm border', currentTags.includes(inbound) ? 'border-primary bg-primary' : 'border-muted')} />
                                {inbound}
                              </CommandItem>
                            ))
                          )}
                        </CommandGroup>
                      </Command>
                      <div className="flex flex-wrap gap-2">
                        {currentTags.map(tag => (
                          <Badge key={tag} variant="secondary" className="flex items-center gap-1">
                            {tag}
                            <X
                              className="h-3 w-3 cursor-pointer"
                              onClick={() => {
                                field.onChange(currentTags.filter(t => t !== tag))
                              }}
                            />
                          </Badge>
                        ))}
                      </div>
                    </div>
                    <FormMessage />
                  </FormItem>
                )
              }}
            />

            {canAssignUsers && (
              <div className="space-y-3 rounded-lg border p-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2 text-sm font-medium">
                    <UserPlus className="h-4 w-4" />
                    <span>{t('group.assignUsers', { defaultValue: 'Assign to users' })}</span>
                  </div>
                  <p className="text-muted-foreground text-xs">
                    {editingGroup
                      ? t('group.assignUsersEditDescription', { defaultValue: 'Add the users picked below to this group. Users that already belong to it are skipped.' })
                      : t('group.assignUsersDescription', { defaultValue: 'Optionally add this group to users right after it is created.' })}
                  </p>
                </div>

                <ToggleGroup
                  type="single"
                  variant="outline"
                  dir={dir}
                  value={assignMode}
                  aria-label={t('group.assignUsers', { defaultValue: 'Assign to users' })}
                  onValueChange={value => {
                    if (!value) return
                    if (value === 'all' && !canAssignAllUsers) return
                    setAssignMode(value as AssignMode)
                  }}
                  className="flex w-full gap-1"
                >
                  <ToggleGroupItem value="none" className="h-8 min-w-0 flex-1 px-2 text-xs">
                    <span className="truncate">{editingGroup ? t('group.assignModeKeep', { defaultValue: "Don't change" }) : t('group.assignModeNone', { defaultValue: 'None' })}</span>
                  </ToggleGroupItem>
                  {canAssignAllUsers && (
                    <ToggleGroupItem value="all" className="h-8 min-w-0 flex-1 px-2 text-xs">
                      <span className="truncate">
                        {usersCountData?.total !== undefined
                          ? t('group.assignModeAllCount', { count: usersCountData.total, defaultValue: 'All users ({{count}})' })
                          : t('group.assignModeAll', { defaultValue: 'All users' })}
                      </span>
                    </ToggleGroupItem>
                  )}
                  <ToggleGroupItem value="selected" className="h-8 min-w-0 flex-1 px-2 text-xs">
                    <span className="truncate">{t('group.assignModeSelected', { defaultValue: 'Selected' })}</span>
                  </ToggleGroupItem>
                </ToggleGroup>

                {assignMode === 'selected' && (
                  <div className="space-y-2">
                    <div className="relative">
                      <Search className="text-muted-foreground pointer-events-none absolute start-2 top-1/2 h-4 w-4 -translate-y-1/2" />
                      <Input value={userSearch} onChange={e => setUserSearch(e.target.value)} placeholder={t('group.searchUsers', { defaultValue: 'Search users' })} className="ps-8" />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-muted-foreground flex items-center gap-1 text-xs">
                        <Users className="h-3.5 w-3.5" />
                        {t('group.selectedUsersCount', { count: selectedUserIds.length, defaultValue: '{{count}} selected' })}
                      </span>
                      <div className="flex items-center gap-1">
                        <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={handleSelectAllUsers} disabled={isSelectingAllUsers || isLoadingUsers}>
                          {isSelectingAllUsers ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : t('group.selectAllUsers', { defaultValue: 'Select all' })}
                        </Button>
                        <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => setSelectedUserIds([])} disabled={selectedUserIds.length === 0}>
                          {t('group.clearSelection', { defaultValue: 'Clear' })}
                        </Button>
                      </div>
                    </div>
                    <div className="max-h-40 space-y-0.5 overflow-y-auto rounded-md border p-1.5">
                      {isLoadingUsers ? (
                        Array.from({ length: 4 }).map((_, index) => (
                          <div key={index} className="flex items-center gap-2 px-2 py-1.5">
                            <Skeleton className="h-4 w-4 rounded-sm" />
                            <Skeleton className="h-4 w-32" />
                          </div>
                        ))
                      ) : usersData?.users && usersData.users.length > 0 ? (
                        usersData.users.map(user => (
                          <label key={user.id} className="hover:bg-accent flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5">
                            <Checkbox checked={selectedUserIds.includes(user.id)} onCheckedChange={checked => handleToggleUser(user.id, checked === true)} />
                            <span className="min-w-0 flex-1 truncate text-sm">{user.username}</span>
                          </label>
                        ))
                      ) : (
                        <p className="text-muted-foreground px-2 py-4 text-center text-xs">{t('group.noUsersFound', { defaultValue: 'No users found' })}</p>
                      )}
                    </div>
                    <p className="text-muted-foreground text-xs">{t('group.assignUsersHint', { defaultValue: 'Users that already belong to this group are skipped automatically.' })}</p>
                  </div>
                )}

                {assignMode === 'all' && (
                  <p className="text-muted-foreground text-xs">{t('group.assignUsersHint', { defaultValue: 'Users that already belong to this group are skipped automatically.' })}</p>
                )}
              </div>
            )}

            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                {t('cancel')}
              </Button>
              <LoaderButton
                type="submit"
                isLoading={addGroupMutation.isPending || modifyGroupMutation.isPending || bulkAddGroupsMutation.isPending}
                loadingText={editingGroup ? t('modifying') : t('creating')}
                className="bg-primary hover:bg-primary/90"
              >
                {editingGroup ? t('edit') : t('create')}
              </LoaderButton>
            </div>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  )
}
