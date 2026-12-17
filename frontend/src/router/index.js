import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'Menu',
      component: () => import('@/MenuPage.vue'),
    },
    {
      path: '/candidates',
      name: 'WIfi Candidates',
      component: () => import('@/Candidates.vue'),
    },
    {
      path: '/ACL',
      name: 'ACL',
      component: () => import('@/ACLPage.vue'),
    },
    {
      path: '/networks',
      name: 'Networks',
      component: () => import('@/NetworksPage.vue'),
    },
    {
      path: '/acl/raw',
      name: 'RawACL',
      component: () => import('@/RawACL.vue'),
    },
    {
      path: '/acl/master/new',
      name: 'NewMasterRule',
      component: () => import('@/EditMasterRule.vue'),
    },
    {
      path: '/acl/master/:id',
      name: 'EditMasterRule',
      component: () => import('@/EditMasterRule.vue'),
    },
    {
      path: '/acl/import',
      name: 'ImportMaster',
      component: () => import('@/ImportPage.vue'),
    },
    {
      path: '/edit/:device/:ruleId',
      name: 'EditRule',
      component: () => import('@/EditRule.vue'),
    },
    {
      path: '/history',
      name: 'History',
      component: () => import('@/HistoryPage.vue'),
    },
    {
      path: '/configuration',
      name: 'Configuration',
      component: () => import('@/Configuration.vue'),
    },
  ],
})

const CHUNK_ERROR = /dynamically imported module|Importing a module script failed|Unable to preload CSS/i
const RELOAD_MARK = 'chunk-reload:' // string; prefix put in front of whatever window.name held

// A stale tab points at chunk hashes that a rebuild removed; a full load fetches the new index.html.
// The mark stops a reload loop when the chunk is still missing after the reload. It lives in
// window.name: it survives a same-tab reload and, unlike sessionStorage, never throws when site
// storage is blocked. The tab's own name stays after the mark and is restored on the next navigation.
router.onError((err, to) => {
  if (!CHUNK_ERROR.test(err?.message) || window.name.startsWith(RELOAD_MARK)) return
  window.name = RELOAD_MARK + window.name
  window.location.assign(to.fullPath)
})

router.afterEach(() => {
  if (window.name.startsWith(RELOAD_MARK)) window.name = window.name.slice(RELOAD_MARK.length)
})

export default router
