import { defineStore } from 'pinia'
import { ref } from 'vue'

// 实例级品牌配置：从后端 system_config 读取，按实例(独立DB)隔离。
// 头部 LOGO 默认用业务线主 logo；底部版权栏用 ziwilogo.png；标题/ICP 各实例不同。
export const useBrandStore = defineStore('brand', () => {
  const CACHE = '?v=20260824'
  const appTitle = ref('知微能碳管理系统')
  // 侧栏顶部品牌文案，默认与 app_title 一致；dna 实例需单独配置为“知微ECMS平台”
  const appSidebarTitle = ref('知微ECMS平台')
  const appLogo = ref('/ziwicloudlogo.jpg' + CACHE)
  const appFooterLogo = ref('/ziwilogo.png' + CACHE)
  const appCopyrightOwner = ref('知微网')
  const appIcp = ref('')
  const loaded = ref(false)

  function apply(map) {
    if (!map) return
    if (map.app_title) appTitle.value = map.app_title
    if (map.app_sidebar_title) appSidebarTitle.value = map.app_sidebar_title
    if (map.app_logo) appLogo.value = map.app_logo + CACHE
    if (map.app_footer_logo) appFooterLogo.value = map.app_footer_logo + CACHE
    if (map.app_copyright_owner !== undefined) appCopyrightOwner.value = map.app_copyright_owner
    if (map.app_icp !== undefined) appIcp.value = map.app_icp
    document.title = appTitle.value
  }

  async function load() {
    try {
      const resp = await fetch('/api/system/config')
      const d = await resp.json()
      const list = (d && d.data && d.data.configs) || (d && d.configs) || []
      const map = {}
      for (const c of list) map[c.config_key] = c.config_value
      apply(map)
    } catch (e) {
      console.warn('[brand] load /api/system/config failed', e)
    }
    loaded.value = true
  }

  return { appTitle, appSidebarTitle, appLogo, appFooterLogo, appCopyrightOwner, appIcp, loaded, load, apply }
})
