/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** 可选的 API base（默认空字符串 = 同源相对路径 `/...`）。 */
  readonly VITE_API_BASE?: string
  /** 仅开发代理使用：后端 FastAPI 地址，默认 http://127.0.0.1:8000。 */
  readonly VITE_API_TARGET?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<Record<string, unknown>, Record<string, unknown>, any>
  export default component
}
