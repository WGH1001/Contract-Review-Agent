import { fileURLToPath, URL } from 'node:url'
import { existsSync } from 'node:fs'
import { defineConfig, type Plugin } from 'vite'
import vue from '@vitejs/plugin-vue'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'

/**
 * Element Plus 深路径按需 resolver（模板组件 + 编程式 API 共用思路）：
 * 官方 ElementPlusResolver 对 v1.1+ 的模板组件 from 是 'element-plus/es'
 * 全量 barrel——组件安装代码带副作用导致 rollup tree-shake 失效，全库
 * 810kB 打进产物。本 resolver 直接指向 components/<kebab>/index 深路径
 * 并附带对应样式副作用，实现真按需。
 */
function elPlusKebab(name: string): string | null {
  if (!/^El[A-Z]/.test(name)) return null
  if (name === 'ElLoadingDirective') return null // v-loading 已在 main.ts 手动注册
  return name
    .slice(2)
    .replace(/([A-Z])/g, '-$1')
    .toLowerCase()
    .replace(/^-/, '')
}

// 嵌套子组件无独立 index.mjs（目录仅含 style），JS 挂在父组件模块内
const EL_PLUS_PARENT_FALLBACK: Record<string, string> = {
  'dropdown-item': 'dropdown',
  'dropdown-menu': 'dropdown',
  'menu-item': 'menu',
  'menu-group': 'menu',
  option: 'select',
  'option-group': 'select',
  'radio-button': 'radio',
  'radio-group': 'radio',
  'skeleton-item': 'skeleton',
  'table-column': 'table',
  'timeline-item': 'timeline',
  'carousel-item': 'carousel',
  'tab-pane': 'tabs',
  'breadcrumb-item': 'breadcrumb',
  'form-item': 'form',
}

const COMPONENTS_DIR = fileURLToPath(
  new URL('./node_modules/element-plus/es/components', import.meta.url),
)

function elPlusComponentInfo(name: string): { name: string; from: string; sideEffects: string } | undefined {
  const kebab = elPlusKebab(name)
  if (!kebab) return undefined
  let target = kebab
  if (!existsSync(`${COMPONENTS_DIR}/${kebab}/index.mjs`)) {
    const parent = EL_PLUS_PARENT_FALLBACK[kebab]
    if (!parent) {
      // 未知嵌套组件：构建期显式暴露，避免静默丢样式/丢组件
      throw new Error(`[elPlusResolver] 未登记的嵌套组件：${name}（components/${kebab}/index.mjs 不存在）`)
    }
    target = parent
  }
  return {
    name,
    from: `element-plus/es/components/${target}/index`,
    sideEffects: `element-plus/es/components/${kebab}/style/css`,
  }
}
function elPlusDeepName(name: string): string | null {
  if (!/^El[A-Z]/.test(name)) return null
  if (name === 'ElLoadingDirective') return null // v-loading 已在 main.ts 手动注册
  const kebab = name
    .slice(2)
    .replace(/([A-Z])/g, '-$1')
    .toLowerCase()
    .replace(/^-/, '')
  return kebab
}

export default defineConfig({
  plugins: [
    vue(),
    // 编程式 API（ElMessage/ElMessageBox）注入深路径；样式由 main.ts 手动补齐
    AutoImport({
      resolvers: [
        (name: string) => {
          if (name === 'ElMessage') {
            return { name: 'ElMessage', from: 'element-plus/es/components/message/index' }
          }
          if (name === 'ElMessageBox') {
            return { name: 'ElMessageBox', from: 'element-plus/es/components/message-box/index' }
          }
          return undefined
        },
      ],
      dts: 'src/auto-imports.d.ts',
    }),
    // 模板组件深路径按需 + 组件样式副作用
    Components({
      resolvers: [(name: string) => elPlusComponentInfo(name)],
    }) as Plugin,
  ],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules')) {
            if (id.includes('element-plus')) {
              // 按需引入后仅打包实际使用的组件子集，单 chunk 即可 <500kB
              return 'vendor-element-plus'
            }
            if (id.includes('echarts')) {
              return 'vendor-echarts'
            }
            if (id.includes('vue') || id.includes('pinia') || id.includes('vue-router')) {
              return 'vendor-vue-core'
            }
            if (id.includes('axios')) {
              return 'vendor-axios'
            }
            return 'vendor-libs'
          }
        },
      },
    },
  },
})
