import { createApp } from 'vue'
import { createPinia } from 'pinia'
// ★ 深路径导入：从 'element-plus' 根入口 import 会拉起全量 barrel，
// 按需引入就失效了——指令必须从组件深路径取
import { ElLoadingDirective } from 'element-plus/es/components/loading/index'

import App from './App.vue'
import router from './router'
import './styles/main.css'

// Element Plus 改为按需引入（unplugin-vue-components 自动解析模板组件），
// 全量 app.use(ElementPlus) 与全量 CSS 已移除；编程式 API（ElMessage/
// ElMessageBox）与 v-loading 指令的样式不经过模板解析器，需手动补齐：
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import 'element-plus/es/components/notification/style/css'
import 'element-plus/es/components/loading/style/css'

const app = createApp(App)

app.use(createPinia())
app.use(router)
// v-loading 指令显式注册（不依赖 resolver 的指令转换，行为确定）
app.directive('loading', ElLoadingDirective)

app.mount('#app')
