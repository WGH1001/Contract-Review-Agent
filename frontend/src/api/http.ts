import axios, { type AxiosInstance, type AxiosRequestConfig, type AxiosResponse } from 'axios'

const AUTH_STORAGE_KEY = 'cra_auth'

const http: AxiosInstance = axios.create({
  baseURL: '/api',
  timeout: 300000, // 300s：大合同 llm 审查与 ReAct 问答的兜底上限（T29）
})

// 请求拦截器：从持久化或内存会话中自动挂载 Bearer Token
http.interceptors.request.use(
  (config) => {
    try {
      const raw = localStorage.getItem(AUTH_STORAGE_KEY)
      if (raw) {
        const parsed = JSON.parse(raw) as { token?: string }
        if (parsed.token && config.headers) {
          config.headers.Authorization = `Bearer ${parsed.token}`
        }
      }
    } catch {
      // 忽略损坏的本地存储
    }
    return config
  },
  (error) => Promise.reject(error),
)

// 响应拦截器：401 自动清除本地会话并跳转 /login（公开分享页 /share/ 豁免，防清会话或误跳登录）
http.interceptors.response.use(
  (response: AxiosResponse) => response,
  (error) => {
    if (error?.response?.status === 401) {
      const onPublicShare =
        typeof window !== 'undefined' && window.location.pathname.startsWith('/share/')
      if (!onPublicShare) {
        localStorage.removeItem(AUTH_STORAGE_KEY)
        if (window.location.pathname !== '/login') {
          window.location.href = '/login'
        }
      }
    }
    return Promise.reject(error)
  },
)

export async function get<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
  const response = await http.get<T>(url, config)
  return response.data
}

export async function post<T>(
  url: string,
  data?: unknown,
  config?: AxiosRequestConfig,
): Promise<T> {
  const response = await http.post<T>(url, data, config)
  return response.data
}

export async function put<T>(
  url: string,
  data?: unknown,
  config?: AxiosRequestConfig,
): Promise<T> {
  const response = await http.put<T>(url, data, config)
  return response.data
}

export async function patch<T>(
  url: string,
  data?: unknown,
  config?: AxiosRequestConfig,
): Promise<T> {
  const response = await http.patch<T>(url, data, config)
  return response.data
}

export async function del<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
  const response = await http.delete<T>(url, config)
  return response.data
}

export default http