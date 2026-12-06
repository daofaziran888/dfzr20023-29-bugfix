import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import JobTimelineView from '@/views/JobTimelineView.vue'
import DagGraphView from '@/views/DagGraphView.vue'
import FryTransferView from '@/views/FryTransferView.vue'
import HarvestWorkbenchView from '@/views/HarvestWorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 特殊视图：job-timeline
    { path: '/disease_ctrl', name: 'disease_ctrl', component: JobTimelineView, props: { moduleKey: 'disease_ctrl' } },
    // 鱼苗转区核验：离线回执上传 + 核验改籍
    { path: '/fry_transfer', name: 'fry_transfer', component: FryTransferView },
    // 收获工作台：来源核验后再确认，防止跨区串苗与并发占用
    { path: '/harvest', name: 'harvest', component: HarvestWorkbenchView },
    // 特殊视图：dag-graph
    { path: '/trace_link', name: 'trace_link', component: DagGraphView, props: { moduleKey: 'trace_link' } },
    // 通用 CRUD 表格
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router