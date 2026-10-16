import { ref } from 'vue'
import { defineStore } from 'pinia'

export interface TaskContextInfo {
  taskId: number
  title: string
  fileName?: string
}

export const useAppStore = defineStore('app', () => {
  const envBadge = ref<string>('V2.0 演示')
  const sidebarCollapsed = ref<boolean>(false)
  const currentTaskContext = ref<TaskContextInfo | null>(null)

  function setCurrentTaskContext(ctx: TaskContextInfo | null): void {
    currentTaskContext.value = ctx
  }

  function toggleSidebar(): void {
    sidebarCollapsed.value = !sidebarCollapsed.value
  }

  return {
    envBadge,
    sidebarCollapsed,
    currentTaskContext,
    setCurrentTaskContext,
    toggleSidebar,
  }
})