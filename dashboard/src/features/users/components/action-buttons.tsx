import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { useClipboard } from '@/hooks/use-clipboard'
import useDirDetection from '@/hooks/use-dir-detection'
import { type UseEditFormValues } from '@/features/users/forms/user-form'
import { getUserById, setUserDisabledById, useActiveNextPlanById, useGetCurrentAdmin, useRemoveUserById, useResetUserDataUsageById, useRevokeUserSubscriptionById, UserResponse, UsersResponse } from '@/service/api'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Cat, Check, Copy, Download, EllipsisVertical, Fingerprint, Gauge, GlobeLock, Hash, KeyRound, Link2Off, ListStart, ListTree, Network, Pencil, PieChart, Power, PowerOff, QrCode, RefreshCcw, ShieldOff, Trash2, UserCog, Users } from 'lucide-react'
import { WireguardIcon, XrayIcon, SingboxIcon, MihomoIcon } from '@/components/icons/format-icons'
import { Code } from 'lucide-react'
import { FC, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { CopyButton } from '@/components/common/copy-button'
import { buildUserEditFormValues } from '@/features/users/utils/user-form-values'
import SubscriptionModal from '@/features/subscriptions/dialogs/subscription-modal'
import AdjustUserUsageDialog from '@/features/users/dialogs/adjust-user-usage-dialog'
import SetOwnerModal from '@/features/users/dialogs/set-owner-modal'
import UsageModal from '@/features/users/dialogs/usage-modal'
import UserModal from '@/features/users/dialogs/user-modal'
import { UserHwidsModal } from '@/features/users/dialogs/user-hwids-modal'
import { UserSubscriptionClientsModal } from '@/features/users/dialogs/user-subscription-clients-modal'
import UserAllIPsModal from '@/features/users/dialogs/user-all-ips-modal'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { invalidateUserMetricsQueries, removeUserFromUsersCache, upsertUserInUsersCache } from '@/utils/usersCache'
import { buildSubscriptionFormatUrl, fetchSubscriptionBlobFromUrl, fetchUserSubscriptionContent, filterWireGuardLinks, resolveSubscriptionPublicUrl, type SubscriptionContentFormat } from '@/utils/subscription-config'
import { useRenewOpenVPNCertificate, useRevokeOpenVPNCertificate, userHasOpenVPNProfile } from '@/service/api/openvpn-user'
import { hasPermission, hasScopeAll } from '@/utils/rbac'

type ActionButtonsProps = {
  user: UserResponse
  isModalHost?: boolean
  renderActions?: boolean
}

export interface SubscribeLink {
  protocol: string
  format: SubscriptionContentFormat
  icon: React.ComponentType<{ className?: string }>
}

const DOWNLOAD_ONLY_PROTOCOLS = ['clash', 'clash-meta', 'sing-box', 'openvpn']
const WIREGUARD_COPY_PROTOCOLS = new Set(['wireguard'])

type ActionButtonsModalState = {
  subscribeUrl: string
  showSubscriptionModal: boolean
  isDeleteDialogOpen: boolean
  isResetUsageDialogOpen: boolean
  isAdjustUsageDialogOpen: boolean
  isRevokeSubDialogOpen: boolean
  isUsageModalOpen: boolean
  isSetOwnerModalOpen: boolean
  isActiveNextPlanModalOpen: boolean
  isSubscriptionClientsModalOpen: boolean
  isHwidsModalOpen: boolean
  isUserAllIPsModalOpen: boolean
}

const actionButtonsModalStateStore = new Map<number, ActionButtonsModalState>()
const actionButtonsUserStore = new Map<number, UserResponse>()
const actionButtonsModalStateListeners = new Map<number, Set<() => void>>()
const actionButtonsGlobalListeners = new Set<() => void>()
const actionButtonsClosingUserIds = new Set<number>()
const actionButtonsClosingTimers = new Map<number, ReturnType<typeof setTimeout>>()
let actionButtonsGlobalStateVersion = 0
const MODAL_EXIT_ANIMATION_MS = 220

const createDefaultModalState = (user: UserResponse): ActionButtonsModalState => ({
  subscribeUrl: user.subscription_url || '',
  showSubscriptionModal: false,
  isDeleteDialogOpen: false,
  isResetUsageDialogOpen: false,
  isAdjustUsageDialogOpen: false,
  isRevokeSubDialogOpen: false,
  isUsageModalOpen: false,
  isSetOwnerModalOpen: false,
  isActiveNextPlanModalOpen: false,
  isSubscriptionClientsModalOpen: false,
  isHwidsModalOpen: false,
  isUserAllIPsModalOpen: false,
})

const ensureModalState = (user: UserResponse): ActionButtonsModalState => {
  if (!actionButtonsUserStore.has(user.id)) {
    actionButtonsUserStore.set(user.id, user)
  }

  const existing = actionButtonsModalStateStore.get(user.id)
  if (existing) return existing
  const initial = createDefaultModalState(user)
  actionButtonsModalStateStore.set(user.id, initial)
  return initial
}

const hasOpenModal = (state: ActionButtonsModalState) =>
  state.showSubscriptionModal ||
  state.isDeleteDialogOpen ||
  state.isResetUsageDialogOpen ||
  state.isAdjustUsageDialogOpen ||
  state.isRevokeSubDialogOpen ||
  state.isUsageModalOpen ||
  state.isSetOwnerModalOpen ||
  state.isActiveNextPlanModalOpen ||
  state.isSubscriptionClientsModalOpen ||
  state.isHwidsModalOpen ||
  state.isUserAllIPsModalOpen

const notifyGlobalListeners = () => {
  actionButtonsGlobalStateVersion += 1
  actionButtonsGlobalListeners.forEach(listener => listener())
}

const syncUserSnapshot = (user: UserResponse) => {
  const currentUser = actionButtonsUserStore.get(user.id)
  if (currentUser === user) return

  actionButtonsUserStore.set(user.id, user)

  const modalState = actionButtonsModalStateStore.get(user.id)
  if (modalState && hasOpenModal(modalState)) {
    actionButtonsModalStateListeners.get(user.id)?.forEach(listener => listener())
    notifyGlobalListeners()
  }
}

const subscribeModalState = (userId: number, listener: () => void) => {
  let listeners = actionButtonsModalStateListeners.get(userId)
  if (!listeners) {
    listeners = new Set()
    actionButtonsModalStateListeners.set(userId, listeners)
  }

  listeners.add(listener)

  return () => {
    const current = actionButtonsModalStateListeners.get(userId)
    if (!current) return
    current.delete(listener)
    if (current.size === 0) {
      actionButtonsModalStateListeners.delete(userId)
    }
  }
}

const subscribeGlobalModalState = (listener: () => void) => {
  actionButtonsGlobalListeners.add(listener)

  return () => {
    actionButtonsGlobalListeners.delete(listener)
  }
}

const getOpenModalUsers = (): UserResponse[] =>
  Array.from(actionButtonsModalStateStore.entries())
    .filter(([userId, state]) => hasOpenModal(state) || actionButtonsClosingUserIds.has(userId))
    .map(([userId]) => actionButtonsUserStore.get(userId))
    .filter((user): user is UserResponse => Boolean(user))

const getGlobalModalStateSnapshot = () => actionButtonsGlobalStateVersion

const updateModalState = (userId: number, updater: (prev: ActionButtonsModalState) => ActionButtonsModalState) => {
  const current = actionButtonsModalStateStore.get(userId)
  if (!current) return

  const wasOpen = hasOpenModal(current)
  const next = updater(current)
  if (next === current) return
  const isOpen = hasOpenModal(next)

  actionButtonsModalStateStore.set(userId, next)

  if (isOpen) {
    const closingTimer = actionButtonsClosingTimers.get(userId)
    if (closingTimer) {
      clearTimeout(closingTimer)
      actionButtonsClosingTimers.delete(userId)
    }
    actionButtonsClosingUserIds.delete(userId)
  } else if (wasOpen) {
    actionButtonsClosingUserIds.add(userId)
    const closingTimer = actionButtonsClosingTimers.get(userId)
    if (closingTimer) {
      clearTimeout(closingTimer)
    }
    actionButtonsClosingTimers.set(
      userId,
      setTimeout(() => {
        actionButtonsClosingUserIds.delete(userId)
        actionButtonsClosingTimers.delete(userId)
        notifyGlobalListeners()
      }, MODAL_EXIT_ANIMATION_MS),
    )
  }

  actionButtonsModalStateListeners.get(userId)?.forEach(listener => listener())
  notifyGlobalListeners()
}

const ActionButtons: FC<ActionButtonsProps> = ({ user, isModalHost = true, renderActions = true }) => {
  const [isEditModalOpen, setEditModalOpen] = useState(false)
  const [isActionsMenuOpen, setActionsMenuOpen] = useState(false)
  const [selectedUser, setSelectedUser] = useState<UserResponse | null>(null)
  const clearSelectedUserTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const clearSubscribeUrlTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const dir = useDirDetection()
  const configContentCacheRef = useRef<Record<string, string>>({})
  const pendingContentFetchRef = useRef<Record<string, Promise<string>>>({})
  const [isRenewOpenVPNDialogOpen, setIsRenewOpenVPNDialogOpen] = useState(false)
  const [isRevokeOpenVPNDialogOpen, setIsRevokeOpenVPNDialogOpen] = useState(false)
  const getModalStateSnapshot = useCallback(() => ensureModalState(user), [user])

  const modalState = useSyncExternalStore(
    useCallback(listener => subscribeModalState(user.id, listener), [user.id]),
    getModalStateSnapshot,
    getModalStateSnapshot,
  )

  const setModalState = useCallback(
    (updater: Partial<ActionButtonsModalState> | ((prev: ActionButtonsModalState) => ActionButtonsModalState)) => {
      ensureModalState(user)
      updateModalState(user.id, prev => (typeof updater === 'function' ? updater(prev) : { ...prev, ...updater }))
    },
    [user, user.id],
  )

  const {
    subscribeUrl,
    showSubscriptionModal,
    isDeleteDialogOpen,
    isResetUsageDialogOpen,
    isAdjustUsageDialogOpen,
    isRevokeSubDialogOpen,
    isUsageModalOpen,
    isSetOwnerModalOpen,
    isActiveNextPlanModalOpen,
    isSubscriptionClientsModalOpen,
    isHwidsModalOpen,
    isUserAllIPsModalOpen,
  } = modalState

  const setSubscribeUrl = useCallback((value: string) => setModalState({ subscribeUrl: value }), [setModalState])
  const setShowSubscriptionModal = useCallback((value: boolean) => setModalState({ showSubscriptionModal: value }), [setModalState])
  const setDeleteDialogOpen = useCallback((value: boolean) => setModalState({ isDeleteDialogOpen: value }), [setModalState])
  const setResetUsageDialogOpen = useCallback((value: boolean) => setModalState({ isResetUsageDialogOpen: value }), [setModalState])
  const setAdjustUsageDialogOpen = useCallback((value: boolean) => setModalState({ isAdjustUsageDialogOpen: value }), [setModalState])
  const setRevokeSubDialogOpen = useCallback((value: boolean) => setModalState({ isRevokeSubDialogOpen: value }), [setModalState])
  const setUsageModalOpen = useCallback((value: boolean) => setModalState({ isUsageModalOpen: value }), [setModalState])
  const setSetOwnerModalOpen = useCallback((value: boolean) => setModalState({ isSetOwnerModalOpen: value }), [setModalState])
  const setIsActiveNextPlanModalOpen = useCallback((value: boolean) => setModalState({ isActiveNextPlanModalOpen: value }), [setModalState])
  const setSubscriptionClientsModalOpen = useCallback((value: boolean) => setModalState({ isSubscriptionClientsModalOpen: value }), [setModalState])
  const setHwidsModalOpen = useCallback((value: boolean) => setModalState({ isHwidsModalOpen: value }), [setModalState])
  const setUserAllIPsModalOpen = useCallback((value: boolean) => setModalState({ isUserAllIPsModalOpen: value }), [setModalState])

  useEffect(() => {
    ensureModalState(user)
    syncUserSnapshot(user)
  }, [user])

  useEffect(() => {
    if (showSubscriptionModal) return
    const nextSubscribeUrl = user.subscription_url || ''
    if (nextSubscribeUrl === subscribeUrl) return
    setSubscribeUrl(nextSubscribeUrl)
  }, [showSubscriptionModal, subscribeUrl, user.subscription_url, setSubscribeUrl])

  const updateUserInCache = (updatedUser: UserResponse) => {
    upsertUserInUsersCache(queryClient, updatedUser)
    invalidateUserMetricsQueries(queryClient)
  }

  const removeUserMutation = useRemoveUserById()
  const resetUserDataUsageMutation = useResetUserDataUsageById({
    mutation: {
      onSuccess: updatedUser => {
        if (updatedUser) {
          updateUserInCache(updatedUser)
        }
      },
    },
  })
  const revokeUserSubscriptionMutation = useRevokeUserSubscriptionById({
    mutation: {
      onSuccess: updatedUser => {
        if (updatedUser) {
          updateUserInCache(updatedUser)
        }
      },
    },
  })
  const activeNextMutation = useActiveNextPlanById({
    mutation: {
      onSuccess: updatedUser => {
        if (updatedUser) {
          updateUserInCache(updatedUser)
        }
      },
    },
  })
  const renewOpenVPNMutation = useRenewOpenVPNCertificate()
  const revokeOpenVPNMutation = useRevokeOpenVPNCertificate()
  const setUserDisabledMutation = useMutation({
    mutationFn: (disabled: boolean) => setUserDisabledById(user.id, { disabled }),
    onSuccess: updatedUser => {
      if (updatedUser) {
        updateUserInCache(updatedUser)
      }
    },
  })
  const hasOpenVPNProfile = userHasOpenVPNProfile(user)
  const isUserDisabled = user.status === 'disabled'
  const { data: currentAdmin } = useGetCurrentAdmin({
    query: {
      staleTime: 5 * 60 * 1000,
      gcTime: 10 * 60 * 1000,
      refetchOnMount: false,
    },
  })
  const canUpdateUsers = hasPermission(currentAdmin, 'users', 'update')
  const canUpdateAllUsers = hasScopeAll(currentAdmin, 'users', 'update')
  const canReadAllUsers = hasScopeAll(currentAdmin, 'users', 'read')
  const canDeleteUsers = hasPermission(currentAdmin, 'users', 'delete')
  const topDropdownActionCount = (canUpdateUsers ? 2 : 0) + (canUpdateAllUsers ? 1 : 0) + (canReadAllUsers ? 1 : 0)
  const middleDropdownActionCount = (canUpdateUsers ? 2 : 0) + 3 + (canUpdateUsers && user.next_plan ? 1 : 0) + (canReadAllUsers ? 1 : 0)
  const destructiveDropdownActionCount = canDeleteUsers ? 1 : 0

  const confirmToggleUserDisabled = async () => {
    const disable = !isUserDisabled
    try {
      await setUserDisabledMutation.mutateAsync(disable)
      toast.success(
        disable
          ? t('userDialog.userDisabled', { username: user.username, defaultValue: 'User «{{username}}» disabled' })
          : t('userDialog.userEnabled', { username: user.username, defaultValue: 'User «{{username}}» enabled' }),
      )
    } catch (error: any) {
      toast.error(error?.data?.detail || error?.message || t('userDialog.toggleFailed', { defaultValue: 'Failed to update user status' }))
    }
  }

  // Create form for user editing
  const userForm = useForm<UseEditFormValues>({
    defaultValues: buildUserEditFormValues(user),
  })

  useEffect(() => {
    return () => {
      if (clearSelectedUserTimeoutRef.current) {
        clearTimeout(clearSelectedUserTimeoutRef.current)
      }
      if (clearSubscribeUrlTimeoutRef.current) {
        clearTimeout(clearSubscribeUrlTimeoutRef.current)
      }
    }
  }, [])

  // Update form when user data changes
  useEffect(() => {
    // Keep background refreshes from clobbering an active edit session.
    if (isEditModalOpen) return

    userForm.reset(buildUserEditFormValues(user))
  }, [user, userForm, isEditModalOpen])

  const subscriptionPublicUrl = useMemo(() => resolveSubscriptionPublicUrl(user.subscription_url), [user.subscription_url])

  const subscribeLinks = useMemo<SubscribeLink[]>(() => {
    if (!user.subscription_url) return []

    return [
      { protocol: 'links', format: 'links', icon: ListTree },
      { protocol: 'links (base64)', format: 'links_base64', icon: Code },
      { protocol: 'xray', format: 'xray', icon: XrayIcon },
      { protocol: 'wireguard', format: 'wireguard', icon: WireguardIcon },
      { protocol: 'openvpn', format: 'openvpn', icon: GlobeLock },
      { protocol: 'clash', format: 'clash', icon: Cat },
      { protocol: 'clash-meta', format: 'clash_meta', icon: MihomoIcon },
      { protocol: 'outline', format: 'outline', icon: GlobeLock },
      { protocol: 'sing-box', format: 'sing_box', icon: SingboxIcon },
    ]
  }, [user.subscription_url])

  const onOpenSubscriptionModal = useCallback(() => {
    if (clearSubscribeUrlTimeoutRef.current) {
      clearTimeout(clearSubscribeUrlTimeoutRef.current)
      clearSubscribeUrlTimeoutRef.current = null
    }
    setSubscribeUrl(user.subscription_url ? user.subscription_url : '')
    setShowSubscriptionModal(true)
  }, [setShowSubscriptionModal, setSubscribeUrl, user.subscription_url])

  const onCloseSubscriptionModal = useCallback(() => {
    setShowSubscriptionModal(false)
    if (clearSubscribeUrlTimeoutRef.current) {
      clearTimeout(clearSubscribeUrlTimeoutRef.current)
    }
    clearSubscribeUrlTimeoutRef.current = setTimeout(() => {
      setSubscribeUrl('')
      clearSubscribeUrlTimeoutRef.current = null
    }, MODAL_EXIT_ANIMATION_MS)
  }, [setShowSubscriptionModal, setSubscribeUrl])

  const { copy, copied } = useClipboard({ timeout: 1500 })

  useEffect(() => {
    configContentCacheRef.current = {}
    pendingContentFetchRef.current = {}
  }, [subscribeLinks])

  // Handlers for menu items
  const handleEdit = async () => {
    if (clearSelectedUserTimeoutRef.current) {
      clearTimeout(clearSelectedUserTimeoutRef.current)
      clearSelectedUserTimeoutRef.current = null
    }

    let latestUser = user
    if (user.id) {
      try {
        latestUser = await getUserById(user.id)
        upsertUserInUsersCache(queryClient, latestUser)
      } catch {
        const cachedData = queryClient.getQueriesData<UsersResponse>({
          queryKey: ['/api/users'],
          exact: false,
        })
        for (const [, data] of cachedData) {
          if (data?.users) {
            const foundUser = data.users.find(u => u.id === user.id)
            if (foundUser) {
              latestUser = foundUser
              break
            }
          }
        }
      }
    }

    userForm.reset(buildUserEditFormValues(latestUser))
    setSelectedUser(latestUser)
    setEditModalOpen(true)
  }

  const closeEditModal = useCallback(() => {
    setEditModalOpen(false)
    if (clearSelectedUserTimeoutRef.current) {
      clearTimeout(clearSelectedUserTimeoutRef.current)
    }
    clearSelectedUserTimeoutRef.current = setTimeout(() => {
      setSelectedUser(null)
      clearSelectedUserTimeoutRef.current = null
    }, 220)
  }, [])

  const handleSetOwner = () => {
    setSetOwnerModalOpen(true)
  }

  const handleCopyUserId = async () => {
    try {
      await navigator.clipboard.writeText(String(user.id))
      toast.success(t('usersTable.copied', { defaultValue: 'Copied to clipboard' }))
    } catch (error) {
      toast.error(t('copyFailed', { defaultValue: 'Failed to copy content' }))
    }
  }

  const handleRevokeSubscription = () => {
    setRevokeSubDialogOpen(true)
  }

  const confirmRevokeSubscription = async () => {
    try {
      await revokeUserSubscriptionMutation.mutateAsync({ userId: user.id })
      toast.success(t('userDialog.revokeSubSuccess', { name: user.username }))
      setRevokeSubDialogOpen(false)
    } catch (error: any) {
      toast.error(t('revokeUserSub.error', { name: user.username, error: error?.message || '' }))
    }
  }

  const handleActiveNextPlan = () => {
    setIsActiveNextPlanModalOpen(true)
  }

  const activeNextPlan = async () => {
    try {
      await activeNextMutation.mutateAsync({ userId: user.id })
      toast.success(t('userDialog.activeNextPlanSuccess', { name: user.username }))
      setIsActiveNextPlanModalOpen(false)
    } catch (error: any) {
      toast.error(t('userDialog.activeNextPlanError', { name: user.username, error: error?.message || '' }))
    }
  }

  const handleResetUsage = () => {
    setResetUsageDialogOpen(true)
  }

  const confirmResetUsage = async () => {
    try {
      await resetUserDataUsageMutation.mutateAsync({ userId: user.id })
      toast.success(t('usersTable.resetUsageSuccess', { name: user.username }))
      setResetUsageDialogOpen(false)
    } catch (error: any) {
      toast.error(t('usersTable.resetUsageFailed', { name: user.username, error: error?.message || '' }))
    }
  }

  const handleUsageState = () => {
    setUsageModalOpen(true)
  }

  const handleDelete = () => {
    setDeleteDialogOpen(true)
  }

  const confirmDelete = async () => {
    try {
      await removeUserMutation.mutateAsync({ userId: user.id })
      toast.success(t('usersTable.deleteSuccess', { name: user.username }))
      setDeleteDialogOpen(false)
      removeUserFromUsersCache(queryClient, user)
    } catch (error: any) {
      toast.error(t('usersTable.deleteFailed', { name: user.username, error: error?.message || '' }))
    }
  }

  // Utility functions
  const isIOS = () => {
    return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
  }

  const isSafariDesktop = () => {
    const userAgent = navigator.userAgent
    return /Safari/.test(userAgent) && !/Chrome|Chromium|CriOS|Edg|OPR|Firefox|FxiOS/.test(userAgent)
  }

  const requiresSynchronousClipboard = () => {
    return isIOS() || isSafariDesktop()
  }

  const showManualCopyAlert = (content: string, type: 'content' | 'url') => {
    const message =
      type === 'content' ? t('copyFailed', { defaultValue: 'Failed to copy automatically. Please copy manually:' }) : t('downloadFailed', { defaultValue: 'Download blocked. Please copy manually:' })
    alert(`${message}\n\n${content}`)
  }

  const fetchContent = (format: SubscriptionContentFormat): Promise<string> => fetchUserSubscriptionContent(user.id, format)

  const fetchBlob = (url: string): Promise<Blob> => fetchSubscriptionBlobFromUrl(url)

  const fetchAndCacheContent = (format: SubscriptionContentFormat): Promise<string> => {
    const cachedContent = configContentCacheRef.current[format]
    if (cachedContent !== undefined) {
      return Promise.resolve(cachedContent)
    }

    const pendingRequest = pendingContentFetchRef.current[format]
    if (pendingRequest) {
      return pendingRequest
    }

    const request = fetchContent(format)
      .then(content => {
        configContentCacheRef.current[format] = content
        return content
      })
      .finally(() => {
        delete pendingContentFetchRef.current[format]
      })

    pendingContentFetchRef.current[format] = request
    return request
  }

  const prefetchCopyableConfigs = () => {
    subscribeLinks.forEach(({ protocol, format }) => {
      if (DOWNLOAD_ONLY_PROTOCOLS.includes(protocol)) return
      void fetchAndCacheContent(format).catch(error => {
        console.error('Failed to prefetch config content:', error)
      })
    })
  }

  const resolveCopyPayload = async (format: SubscriptionContentFormat, type: string) => {
    const raw = await fetchAndCacheContent(WIREGUARD_COPY_PROTOCOLS.has(type) ? 'links' : format)
    if (WIREGUARD_COPY_PROTOCOLS.has(type)) {
      const onlyWg = filterWireGuardLinks(raw)
      if (!onlyWg) {
        throw new Error('No WireGuard links')
      }
      return onlyWg
    }
    return raw
  }

  const handleLinksCopy = async (format: SubscriptionContentFormat, type: string) => {
    try {
      const cacheKey = WIREGUARD_COPY_PROTOCOLS.has(type) ? 'links' : format
      const cachedContent = configContentCacheRef.current[cacheKey]
      if (cachedContent !== undefined) {
        const payload = WIREGUARD_COPY_PROTOCOLS.has(type) ? filterWireGuardLinks(cachedContent) : cachedContent
        if (!payload) {
          toast.error(t('copyFailed', { defaultValue: 'Failed to copy content' }))
          return
        }
        const copiedSuccessfully = await copy(payload)
        if (copiedSuccessfully) {
          toast.success(`${type} ${t('usersTable.copied', { defaultValue: 'Copied to clipboard' })}`)
        } else {
          toast.error(t('copyFailed', { defaultValue: 'Failed to copy content' }))
        }
        return
      }

      if (requiresSynchronousClipboard()) {
        void fetchAndCacheContent(cacheKey).catch(error => {
          console.error('Failed to fetch config content:', error)
        })
        toast.info(t('copyPrepareRetry', { defaultValue: 'Preparing configuration. Tap again to copy.' }))
        return
      }

      const content = await resolveCopyPayload(format, type)
      const copiedSuccessfully = await copy(content)
      if (copiedSuccessfully) {
        toast.success(`${type} ${t('usersTable.copied', { defaultValue: 'Copied to clipboard' })}`)
      } else {
        toast.error(t('copyFailed', { defaultValue: 'Failed to copy content' }))
      }
    } catch (error) {
      toast.error(t('copyFailed', { defaultValue: 'Failed to copy content' }))
    }
  }

  const handleConfigDownload = async (format: SubscriptionContentFormat, type: string) => {
    try {
      const link = buildSubscriptionFormatUrl(user.subscription_url, format)
      if (isIOS()) {
        // iOS: open in new tab or show content
        const newWindow = window.open(link, '_blank')
        if (!newWindow) {
          const content = await fetchContent(format)
          showManualCopyAlert(content, 'url')
        } else {
          toast.success(t('downloadSuccess', { defaultValue: 'Configuration opened in new tab' }))
        }
      } else {
        // Non-iOS: regular download
        const blob = await fetchBlob(link)
        const url = window.URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        const ext = type === 'wireguard' ? 'zip' : type === 'openvpn' ? 'ovpn' : 'yaml'
        a.download = `${user.username}.${ext}`
        document.body.appendChild(a)
        a.click()
        window.URL.revokeObjectURL(url)
        document.body.removeChild(a)
        toast.success(t('usersTable.downloadStarted', { defaultValue: 'Download started' }))
      }
    } catch (error) {
      toast.error(t('downloadFailed', { defaultValue: 'Failed to download config' }))
    }
  }

  const handleCopyOrDownload = (format: SubscriptionContentFormat, type: string) => {
    if (DOWNLOAD_ONLY_PROTOCOLS.includes(type)) {
      handleConfigDownload(format, type)
    } else {
      handleLinksCopy(format, type)
    }
  }

  const handleOpenVPNDownload = () => {
    void handleConfigDownload('openvpn', 'openvpn')
  }

  const confirmRenewOpenVPN = async () => {
    try {
      const updatedUser = await renewOpenVPNMutation.mutateAsync(user.id)
      updateUserInCache(updatedUser)
      toast.success(t('openvpn.renewSuccess', { name: user.username }))
      setIsRenewOpenVPNDialogOpen(false)
    } catch (error: any) {
      toast.error(error?.data?.detail || error?.message || t('openvpn.renewFailed'))
    }
  }

  const confirmRevokeOpenVPN = async () => {
    try {
      const updatedUser = await revokeOpenVPNMutation.mutateAsync(user.id)
      updateUserInCache(updatedUser)
      toast.success(t('openvpn.revokeSuccess', { name: user.username }))
      setIsRevokeOpenVPNDialogOpen(false)
    } catch (error: any) {
      toast.error(error?.data?.detail || error?.message || t('openvpn.revokeFailed'))
    }
  }

  return (
    <>
      {renderActions && (
        <div className="flex items-center justify-end" onClick={e => e.stopPropagation()} onPointerDown={e => e.stopPropagation()}>
          {canUpdateUsers && (
            <Button size="icon" variant="ghost" onClick={handleEdit} className="md:hidden">
              <Pencil className="h-4 w-4" />
            </Button>
          )}
          <TooltipProvider>
            <CopyButton
              value={subscriptionPublicUrl}
              copiedMessage="usersTable.copied"
              defaultMessage="usersTable.copyLink"
              icon="link"
              showToast={true}
              toastSuccessMessage="userSettings.subscriptionUrlCopied"
            />
            <Tooltip>
              <DropdownMenu
                onOpenChange={open => {
                  if (open) prefetchCopyableConfigs()
                }}
              >
                <DropdownMenuTrigger asChild>
                  <TooltipTrigger asChild>
                    <Button size="icon" variant="ghost">
                      {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                    </Button>
                  </TooltipTrigger>
                </DropdownMenuTrigger>
                <DropdownMenuContent>
                  {subscribeLinks.map((item, index) => (
                    <DropdownMenuItem dir="ltr" key={index} onClick={() => handleCopyOrDownload(item.format, item.protocol)}>
                      <item.icon className="mr-2 h-4 w-4" />
                      {item.protocol}
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
              <TooltipContent>{copied ? t('usersTable.copied') : t('usersTable.copyConfigs')}</TooltipContent>
            </Tooltip>
            {user.subscription_url && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button type="button" size="icon" variant="ghost" aria-label={t('openvpn.downloadProfile')} onClick={handleOpenVPNDownload}>
                    <Download className="h-4 w-4" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{t('openvpn.downloadProfile')}</TooltipContent>
              </Tooltip>
            )}
            <Tooltip>
              <TooltipTrigger asChild>
                <div>
                  <Button type="button" size="icon" variant="ghost" aria-label={t('qrcodeDialog.title')} onClick={onOpenSubscriptionModal}>
                    <QrCode className="h-4 w-4" />
                  </Button>
                </div>
              </TooltipTrigger>
              <TooltipContent>{t('qrcodeDialog.title')}</TooltipContent>
            </Tooltip>
          </TooltipProvider>
          <DropdownMenu modal={false} open={isActionsMenuOpen} onOpenChange={setActionsMenuOpen}>
            <DropdownMenuTrigger asChild>
              <Button size="icon" variant="ghost">
                <EllipsisVertical className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              onPointerDownOutside={() => setActionsMenuOpen(false)}
              onInteractOutside={() => setActionsMenuOpen(false)}
              onEscapeKeyDown={() => setActionsMenuOpen(false)}
            >
              {canUpdateUsers && (
                <DropdownMenuItem className="hidden md:flex" onSelect={handleEdit}>
                  <Pencil className="mr-2 h-4 w-4" />
                  <span>{t('edit')}</span>
                </DropdownMenuItem>
              )}

              {canUpdateUsers && (
                <DropdownMenuItem
                  onSelect={() => {
                    void confirmToggleUserDisabled()
                  }}
                  disabled={setUserDisabledMutation.isPending}
                >
                  {isUserDisabled ? <Power className="mr-2 h-4 w-4" /> : <PowerOff className="mr-2 h-4 w-4" />}
                  <span>
                    {isUserDisabled
                      ? t('enable', { defaultValue: 'Enable' })
                      : t('disable', { defaultValue: 'Disable' })}
                  </span>
                </DropdownMenuItem>
              )}

              {canUpdateAllUsers && (
                <DropdownMenuItem onSelect={handleSetOwner}>
                  <UserCog className="mr-2 h-4 w-4" />
                  <span>{t('setOwnerModal.title')}</span>
                </DropdownMenuItem>
              )}

              {canReadAllUsers && (
                <DropdownMenuItem onSelect={handleCopyUserId}>
                  <Hash className="mr-2 h-4 w-4" />
                  <span>{t('copyUserId')}</span>
                </DropdownMenuItem>
              )}

              {topDropdownActionCount > 0 && middleDropdownActionCount > 0 && <DropdownMenuSeparator />}

              {/* Revoke Sub */}
              {canUpdateUsers && (
                <DropdownMenuItem onSelect={handleRevokeSubscription}>
                  <Link2Off className="mr-2 h-4 w-4" />
                  <span>{t('userDialog.revokeSubscription')}</span>
                </DropdownMenuItem>
              )}

              {canUpdateUsers && user.subscription_url && (
                <>
                  <DropdownMenuItem onSelect={() => setIsRenewOpenVPNDialogOpen(true)}>
                    <KeyRound className="mr-2 h-4 w-4" />
                    <span>{t('openvpn.renewCertificate')}</span>
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => setIsRevokeOpenVPNDialogOpen(true)} disabled={!hasOpenVPNProfile}>
                    <ShieldOff className="mr-2 h-4 w-4" />
                    <span>{t('openvpn.revokeCertificate')}</span>
                  </DropdownMenuItem>
                </>
              )}

              {canUpdateUsers && (
                <DropdownMenuItem onSelect={() => setAdjustUsageDialogOpen(true)}>
                  <Gauge className="mr-2 h-4 w-4" />
                  <span>{t('userDialog.adjustUsage', { defaultValue: 'Adjust Usage' })}</span>
                </DropdownMenuItem>
              )}

              {canUpdateUsers && (
                <DropdownMenuItem onSelect={handleResetUsage}>
                  <RefreshCcw className="mr-2 h-4 w-4" />
                  <span>{t('userDialog.resetUsage')}</span>
                </DropdownMenuItem>
              )}

              {/* Usage State */}
              <DropdownMenuItem onSelect={handleUsageState}>
                <PieChart className="mr-2 h-4 w-4" />
                <span>{t('userDialog.usage')}</span>
              </DropdownMenuItem>

              {/* Active Next Plan */}
              {canUpdateUsers && user.next_plan && (
                <DropdownMenuItem onSelect={handleActiveNextPlan}>
                  <ListStart className="mr-2 h-4 w-4" />
                  <span>{t('usersTable.activeNextPlanSubmit')}</span>
                </DropdownMenuItem>
              )}

              {/* Subscription Info */}
              <DropdownMenuItem onSelect={() => setSubscriptionClientsModalOpen(true)}>
                <Users className="mr-2 h-4 w-4" />
                <span>{t('subscriptionClients.clients', { defaultValue: 'Clients' })}</span>
              </DropdownMenuItem>

              <DropdownMenuItem onSelect={() => setHwidsModalOpen(true)}>
                <Fingerprint className="mr-2 h-4 w-4" />
                <span>{t('hwids.title', { defaultValue: 'Hardware IDs' })}</span>
              </DropdownMenuItem>

              {canReadAllUsers && (
                <DropdownMenuItem onSelect={() => setUserAllIPsModalOpen(true)}>
                  <Network className="mr-2 h-4 w-4" />
                  <span>{t('userAllIPs.ipAddresses', { defaultValue: 'IP addresses' })}</span>
                </DropdownMenuItem>
              )}

              {middleDropdownActionCount > 0 && destructiveDropdownActionCount > 0 && <DropdownMenuSeparator className="hidden md:block" />}

              {/* Trash */}
              {canDeleteUsers && (
                <DropdownMenuItem onSelect={handleDelete} className="text-red-600">
                  <Trash2 className="mr-2 h-4 w-4" />
                  <span>{t('remove')}</span>
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      )}

      {isModalHost && (
        <div className="contents" onClick={e => e.stopPropagation()}>
          {/* Subscription Modal */}
          {subscribeUrl && (
            <SubscriptionModal
              open={showSubscriptionModal}
              subscribeUrl={subscribeUrl}
              userId={user.id}
              username={user.username}
              groupQuotas={user.group_quotas}
              onCloseModal={onCloseSubscriptionModal}
            />
          )}

          {/* Active Next Plan Confirm Dialog */}
          <AlertDialog open={isActiveNextPlanModalOpen} onOpenChange={setIsActiveNextPlanModalOpen}>
            <AlertDialogContent dir={dir}>
              <AlertDialogHeader>
                <AlertDialogTitle>{t('usersTable.activeNextPlanTitle')}</AlertDialogTitle>
                <AlertDialogDescription>{t('usersTable.activeNextPlanPrompt', { name: user.username })}</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => setIsActiveNextPlanModalOpen(false)}>{t('usersTable.cancel')}</AlertDialogCancel>
                <AlertDialogAction onClick={activeNextPlan} disabled={activeNextMutation.isPending}>
                  {t('usersTable.activeNextPlanSubmit')}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          {/* Delete User Confirm Dialog */}
          <AlertDialog open={isDeleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
            <AlertDialogContent dir={dir}>
              <AlertDialogHeader>
                <AlertDialogTitle>{t('usersTable.deleteUserTitle')}</AlertDialogTitle>
                <AlertDialogDescription>{t('usersTable.deleteUserPrompt', { name: user.username })}</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => setDeleteDialogOpen(false)}>{t('usersTable.cancel')}</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={confirmDelete} disabled={removeUserMutation.isPending}>
                  {t('usersTable.delete')}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          {/* Reset Usage Confirm Dialog */}
          <AlertDialog open={isResetUsageDialogOpen} onOpenChange={setResetUsageDialogOpen}>
            <AlertDialogContent dir={dir}>
              <AlertDialogHeader>
                <AlertDialogTitle>{t('usersTable.resetUsageTitle')}</AlertDialogTitle>
                <AlertDialogDescription>{t('usersTable.resetUsagePrompt', { name: user.username })}</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => setResetUsageDialogOpen(false)}>{t('usersTable.cancel')}</AlertDialogCancel>
                <AlertDialogAction onClick={confirmResetUsage} disabled={resetUserDataUsageMutation.isPending}>
                  {t('usersTable.resetUsageSubmit')}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          {/* Revoke Subscription Confirm Dialog */}
          <AlertDialog open={isRevokeSubDialogOpen} onOpenChange={setRevokeSubDialogOpen}>
            <AlertDialogContent dir={dir}>
              <AlertDialogHeader>
                <AlertDialogTitle>{t('revokeUserSub.title')}</AlertDialogTitle>
                <AlertDialogDescription>{t('revokeUserSub.prompt', { username: user.username })}</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => setRevokeSubDialogOpen(false)}>{t('usersTable.cancel')}</AlertDialogCancel>
                <AlertDialogAction onClick={confirmRevokeSubscription} disabled={revokeUserSubscriptionMutation.isPending}>
                  {t('revokeUserSub.title')}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          <AlertDialog open={isRenewOpenVPNDialogOpen} onOpenChange={setIsRenewOpenVPNDialogOpen}>
            <AlertDialogContent dir={dir}>
              <AlertDialogHeader>
                <AlertDialogTitle>{t('openvpn.renewCertificate')}</AlertDialogTitle>
                <AlertDialogDescription>{t('openvpn.renewPrompt', { name: user.username })}</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => setIsRenewOpenVPNDialogOpen(false)}>{t('usersTable.cancel')}</AlertDialogCancel>
                <AlertDialogAction onClick={confirmRenewOpenVPN} disabled={renewOpenVPNMutation.isPending}>
                  {t('openvpn.renewCertificate')}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          <AlertDialog open={isRevokeOpenVPNDialogOpen} onOpenChange={setIsRevokeOpenVPNDialogOpen}>
            <AlertDialogContent dir={dir}>
              <AlertDialogHeader>
                <AlertDialogTitle>{t('openvpn.revokeCertificate')}</AlertDialogTitle>
                <AlertDialogDescription>{t('openvpn.revokePrompt', { name: user.username })}</AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => setIsRevokeOpenVPNDialogOpen(false)}>{t('usersTable.cancel')}</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={confirmRevokeOpenVPN} disabled={revokeOpenVPNMutation.isPending}>
                  {t('openvpn.revokeCertificate')}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          <UsageModal open={isUsageModalOpen} onClose={() => setUsageModalOpen(false)} userId={user.id} />

          {canUpdateUsers && (
            <AdjustUserUsageDialog
              user={user}
              isOpen={isAdjustUsageDialogOpen}
              onClose={() => setAdjustUsageDialogOpen(false)}
            />
          )}

          {canUpdateAllUsers && (
            <SetOwnerModal
              open={isSetOwnerModalOpen}
              onClose={() => setSetOwnerModalOpen(false)}
              userId={user.id}
              username={user.username}
              currentOwner={user.admin?.username}
              onSuccess={(updatedUser?: UserResponse) => {
                if (updatedUser) {
                  updateUserInCache(updatedUser)
                }
              }}
            />
          )}

          {/* UserSubscriptionClientsModal */}
          <UserSubscriptionClientsModal isOpen={isSubscriptionClientsModalOpen} onOpenChange={setSubscriptionClientsModalOpen} userId={user.id} username={user.username} />

          <UserHwidsModal isOpen={isHwidsModalOpen} onOpenChange={setHwidsModalOpen} userId={user.id} username={user.username} />

          {canReadAllUsers && <UserAllIPsModal isOpen={isUserAllIPsModalOpen} onOpenChange={setUserAllIPsModalOpen} userId={user.id} username={user.username} />}
        </div>
      )}

      {/* Edit User Modal */}
      {selectedUser && (
        <div className="contents" onClick={e => e.stopPropagation()}>
          <UserModal
            isDialogOpen={isEditModalOpen}
            onOpenChange={open => {
              if (open) setEditModalOpen(true)
              else closeEditModal()
            }}
            form={userForm}
            editingUser={true}
            editingUserId={selectedUser.id}
            editingUserData={selectedUser}
            onSuccessCallback={() => {
              // No need to invalidate - cache is already updated by the modal
              closeEditModal()
            }}
          />
        </div>
      )}
    </>
  )
}

export const ActionButtonsModalHost: FC = () => {
  const modalStateVersion = useSyncExternalStore(subscribeGlobalModalState, getGlobalModalStateSnapshot, getGlobalModalStateSnapshot)
  const usersWithOpenModals = useMemo(() => getOpenModalUsers(), [modalStateVersion])

  if (usersWithOpenModals.length === 0) return null

  return (
    <div className="hidden" aria-hidden="true">
      {usersWithOpenModals.map(user => (
        <ActionButtons key={`modal-host-${user.id}`} user={user} renderActions={false} />
      ))}
    </div>
  )
}

export default ActionButtons
