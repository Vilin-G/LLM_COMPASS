/**
 * 极简 hash 路由（零依赖，不引入 vue-router）：
 * - 支持 `#/chat`（默认）、`#/library`、`#/admin`；
 * - 未知/空 hash 规范化为 `#/chat`；
 * - 监听 `hashchange`，并防御性监听 `popstate`；
 * - 模块级单例 ref，侧栏导航与 App 主区共享同一路由状态。
 */

import { ref } from 'vue'

export type AppRoute = 'chat' | 'library' | 'admin'

const VALID_ROUTES: readonly AppRoute[] = ['chat', 'library', 'admin']

export function normalizeRoute(value: unknown): AppRoute {
  if (typeof value === 'string' && (VALID_ROUTES as readonly string[]).includes(value)) {
    return value as AppRoute
  }
  return 'chat'
}

export function parseHashRoute(hash: string): AppRoute {
  const raw = String(hash ?? '')
    .replace(/^#/, '')
    .replace(/^\/+/, '')
    .split(/[/?#]/)[0]
    ?.trim()
    .toLowerCase()
  return normalizeRoute(raw)
}

export function hashForRoute(route: AppRoute): string {
  return `#/${normalizeRoute(route)}`
}

const currentRoute = ref<AppRoute>('chat')
let listenerAttached = false

function readHash(): string {
  return typeof window === 'undefined' ? '' : window.location.hash
}

function writeLocationHash(route: AppRoute, replace: boolean): void {
  if (typeof window === 'undefined') return
  const target = hashForRoute(route)
  if (window.location.hash === target) return
  if (replace) {
    try {
      window.history.replaceState(null, '', target)
      return
    } catch {
      /* fall through to location.hash */
    }
  }
  window.location.hash = target
}

function handleLocationChange(): void {
  const hash = readHash()
  const parsed = parseHashRoute(hash)
  if (hash !== hashForRoute(parsed)) {
    writeLocationHash(parsed, true)
  }
  currentRoute.value = parsed
}

function ensureListener(): void {
  if (typeof window === 'undefined' || listenerAttached) return
  listenerAttached = true
  window.addEventListener('hashchange', handleLocationChange)
  window.addEventListener('popstate', handleLocationChange)
}

export function useHashRoute() {
  ensureListener()
  if (typeof window !== 'undefined') {
    // 与地址栏保持同步：兼容测试或外部直接改写 location.hash 的场景。
    const parsed = parseHashRoute(readHash())
    if (window.location.hash !== hashForRoute(parsed)) {
      writeLocationHash(parsed, true)
    }
    currentRoute.value = parsed
  }

  function navigate(route: AppRoute, options: { replace?: boolean } = {}): void {
    const target = normalizeRoute(route)
    currentRoute.value = target
    writeLocationHash(target, options.replace === true)
  }

  return {
    route: currentRoute,
    currentRoute,
    navigate,
  }
}
