# 【架构侧变更同步 · T28 之后】写给 Gemini 的三笔 commit 说明与新代码规范

> 你（Gemini）交付 T28 后，架构侧（审查 AI）做了三次后续 commit。本文件是
> 完整同步：**重点是第四节"新代码规范"——你之后写本项目前端/后端代码必须
> 遵守**，否则构建或运行会出错。

## 一、commit 链（T28 交付之后）

| commit | 主题 | 性质 |
|---|---|---|
| `e0c9e18` | T28 收官入库 + **Element Plus 按需引入迁移** | 你的 T28 三视图 + 架构侧体积优化 |
| `318decb` | 按需引入收尾：移除全部 10 文件 ElMessage 根 barrel 显式导入 | 架构侧 |
| `b1cdd6a` | fix：创建审查任务 FK 约束失败（creator_id 错传修复） | 实测 bug 回归 |

## 二、按需引入迁移（e0c9e18 + 318decb，影响面最大）

### 背景
你 T28 的 manualChunks 分包没有消除 chunk 告警（`vendor-element-plus`
单 chunk 811kB）。深挖后发现：官方 `ElementPlusResolver` 对模板组件与
ElMessage 的注入来源是 **`element-plus/es` 根 barrel**，且组件安装代码带
副作用 → rollup tree-shake 失效 → 全库 810kB 进包（字母切分 chunk 也不行，
组件互相引用成环报 Circular）。

### 架构侧实施的方案
1. 新增 devDeps：`unplugin-auto-import` + `unplugin-vue-components`；
2. `vite.config.ts` 改用**自研深路径 resolver**：
   - 模板组件 → `element-plus/es/components/<kebab>/index` + 对应
     `style/css` 副作用；
   - ElMessage/ElMessageBox（AutoImport）→ 同样深路径；
   - **嵌套子组件无独立 index.mjs**（如 menu-item/dropdown-item/
     table-column/timeline-item/skeleton-item/option/radio-button 等，
     目录里只有 style，JS 挂在父组件模块），resolver 用 fs 检测 +
     `EL_PLUS_PARENT_FALLBACK` 映射表兜底（menu-item→menu 等 7+ 例），
     **未登记的嵌套组件会在构建期显式报错**（防静默丢组件/丢样式）；
3. `main.ts`：移除全量 `app.use(ElementPlus)` 与全量 CSS；`v-loading`
   指令显式注册；ElMessage/ElMessageBox/v-loading 的样式在 main.ts 手动
   `import 'element-plus/es/components/xxx/style/css'` 补齐；
4. 移除了 9 个文件里所有 `import { ElMessage } from 'element-plus'`
   根 barrel 值导入（`import type` 类型导入保留，会被擦除无害）；
5. `tsconfig.json` 移出 `vite.config.ts`（unplugin 的 .d.mts 与旧版
   TS 语法解析冲突）；`auto-imports.d.ts` / `components.d.ts` 两个生成
   声明文件已入库。

### 成效
element-plus JS **810.76 → 336.35 kB（-58%）**、CSS 361→167 kB、
总包 gzip 557→390 kB；`npm run build` **零错误零警告零 circular**。

## 三、creator_id FK 修复（b1cdd6a）

### 根因（实测 bug）
前端 `TasksView.vue` 上传时把 `authStore.user.tenant_id`（=3，部门 id）
错当 `creator_id` 传给后端，而 `review_tasks.creator_id` 是
**`users.id` 外键**（种子用户只有 id 1/2）→ `IntegrityError:
FOREIGN KEY constraint failed`，创建审查任务必失败。

### 修复
- 后端 `backend/routers/tasks.py` `create_tasks`：**删除
  `creator_id: int = Form(None)` 前端传参**，改为
  `current_user = Depends(get_optional_user)` 从 Bearer token 解析
  username → 查 users 表取真实 id；查无此人置 None（列可空）。
  **不信任前端传参**；同时补 `from typing import Optional` 导入。
- 前端 `TasksView.vue`：删除 creator_id 的 formData.append。
- 回归：215 passed 全绿 + build 零错误 + TestClient 实弹全链路
  （登录→上传真实样本→审查 done→13 发现→creator_id=1 真实用户 id）。

## 四、★新代码规范（你之后写本项目代码必须遵守）

### 前端
1. **禁止再写** `import { ElMessage } from 'element-plus'` 或任何
   `import { El* } from 'element-plus'` 根 barrel 值导入——ElMessage/
   ElMessageBox 由 AutoImport 自动注入，**代码里直接用**（无需 import）；
2. 模板 `el-*` 组件直接用，自动按需解析；**若使用新的嵌套子组件**
   （如 ElTabPane/ElCarouselItem/ElBreadcrumbItem 这类），必须先在
   `vite.config.ts` 的 `EL_PLUS_PARENT_FALLBACK` 映射表登记
   （子组件 kebab → 父组件 kebab），否则构建期会显式报错；
3. `import type { ... } from 'element-plus'` 类型导入允许保留；
4. `v-loading` 指令已全局注册，模板直接用；
5. 不要动 `main.ts` 里的样式补齐 import 与指令注册。

### 后端
6. **凡是有外键约束的字段（如 creator_id→users.id），绝不从前端
   表单/query 信任传参**——一律由后端从 token 身份解析或服务端查证；
7. 新增接口若需要"当前用户"，用 `Depends(get_optional_user)`
   （backend/auth.py，宽松模式；REQUIRE_AUTH=1 时强制）。

### 通用
8. 依赖白名单新增：`unplugin-auto-import` / `unplugin-vue-components`
   （devDeps），除此之外仍禁新增第三方库；
9. `auto-imports.d.ts` / `components.d.ts` 是生成物但已入库，勿手改；
   生成脚本先于 vue-tsc 执行（build 脚本顺序：vue-tsc && vite build，
   全新克隆后先 `npx vite build` 一次生成 dts 再跑完整 build）。

## 五、当前基线

- 后端：215 项测试全绿；前端：`npm run build` 零错误零警告；
- 实测环境已跑通：登录/大盘/任务创建（rules 模式全链路 done）；
  llm 模式与法务问答依赖 `ZHIPU_API_KEY` 环境变量（已配置）。
- 下一步（W8）：Docker 完整编排（前端 Nginx + 后端 + PostgreSQL）、
  全链路联调与演示准备。
