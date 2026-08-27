<template>
<div class="page">
  <h2 class="title">操作日志</h2>
  <p class="subtitle">系统所有写操作（用户/权限/配置/报警/规则/导入/核查）均在此留痕，操作人取自登录身份。</p>

  <div class="toolbar">
    <label>用户：</label>
    <select v-model="fu" @change="pg = 1; load()" class="sel">
      <option value="">全部用户</option>
      <option v-for="u in users" :key="u" :value="u">{{ u }}</option>
    </select>
    <label>操作类型：</label>
    <select v-model="fa" @change="pg = 1; load()" class="sel">
      <option value="">全部操作</option>
      <option v-for="a in actions" :key="a" :value="a">{{ a }}</option>
    </select>
    <span class="total">共 {{ total }} 条</span>
  </div>

  <div v-if="loading" class="loading">加载中...</div>

  <div v-else-if="logs.length" class="section">
    <table>
      <thead><tr><th>时间</th><th>用户名</th><th>操作</th><th>目标</th><th>详情</th></tr></thead>
      <tbody>
        <tr v-for="l in logs" :key="l.id">
          <td class="nowrap">{{ l.created_at }}</td>
          <td>{{ l.username }}</td>
          <td><span class="badge badge-i">{{ l.action }}</span></td>
          <td class="nowrap">{{ l.target || '—' }}</td>
          <td class="td-detail">{{ l.details || '—' }}</td>
        </tr>
      </tbody>
    </table>
    <div class="pager">
      <button :disabled="pg <= 1" @click="pg--; load()">上一页</button>
      <span>第 {{ pg }} / {{ maxPage }} 页</span>
      <button :disabled="pg >= maxPage" @click="pg++; load()">下一页</button>
    </div>
  </div>

  <div v-else class="section empty">
    暂无操作日志。执行任意写操作（如修改系统配置、处理报警、新增报警规则、导入数据）后即会在此留痕。
  </div>
</div>
</template>
<script setup>
import { ref, computed, onMounted } from 'vue'
import { useEnergyStore } from '../store/energy'

const store = useEnergyStore()
const logs = ref([])
const users = ref([])
const actions = ref([])
const total = ref(0)
const pg = ref(1)
const pageSize = 20
const fu = ref('')
const fa = ref('')
const loading = ref(true)

const maxPage = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))

// 过滤与分页均由服务端完成（原实现在前端本地过滤，会导致「筛选后只剩本页命中项」的假结果）
async function load() {
  loading.value = true
  try {
    const qs = new URLSearchParams({ page: pg.value, page_size: pageSize })
    if (fu.value) qs.append('username', fu.value)
    if (fa.value) qs.append('action', fa.value)
    const d = await store.fetchJSONRaw('/api/system/logs?' + qs.toString()) || {}
    logs.value = d.items || []
    total.value = d.total || 0
    users.value = d.usernames || []
    actions.value = d.actions || []
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>
<style scoped>
.page{display:flex;flex-direction:column;gap:16px}
.title{font-size:18px;color:#333;margin:0}
.subtitle{font-size:12px;color:#888;margin:0}
.toolbar{display:flex;align-items:center;gap:10px;background:#fff;padding:12px 16px;border-radius:10px;border:1px solid #e8eaed;font-size:13px;color:#666;flex-wrap:wrap}
.sel{padding:6px 10px;border:1px solid #ddd;border-radius:6px;font-size:13px}
.total{margin-left:auto;color:#0d7377;font-weight:600}
.section{background:#fff;border:1px solid #e8eaed;border-radius:10px;padding:20px;overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:10px 12px;border-bottom:1px solid #f0f0f0;text-align:left;vertical-align:top}
th{background:#f5f7fa;color:#666;white-space:nowrap}
.nowrap{white-space:nowrap}
.td-detail{color:#555;max-width:520px;word-break:break-word}
.badge{padding:2px 8px;border-radius:4px;font-size:11px;white-space:nowrap}
.badge-i{background:#e3f2fd;color:#1976d2}
.pager{margin-top:16px;display:flex;align-items:center;justify-content:center;gap:16px;font-size:13px;color:#666}
.pager button{padding:6px 14px;border:1px solid #ddd;border-radius:6px;background:#fff;cursor:pointer}
.pager button:disabled{opacity:0.4;cursor:not-allowed}
.loading{text-align:center;padding:60px;color:#aaa}
.empty{text-align:center;padding:50px;color:#aaa;font-size:13px}
</style>
