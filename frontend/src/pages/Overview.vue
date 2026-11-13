<script setup>
import {ref,computed,onMounted,onBeforeUnmount} from 'vue'
import {ArrowRight,ArrowUpRight,Globe2,Radio,Telescope,Layers3,RefreshCw} from 'lucide-vue-next'
import {api,action,fmt,date,statusNames} from '../api'
import Chart from '../components/Chart.vue'
import {successOption,rankGroupOption} from '../charts'
const emit=defineEmits(['navigate'])
const data=ref(null),datasets=ref([]),tasks=ref([]),anomalies=ref([])
const selectedTask=ref(''),loading=ref(false)
async function load({background=false}={}){loading.value=true;await action(async()=>{[datasets.value,tasks.value,anomalies.value]=await Promise.all([api('/datasets'),api('/tasks'),api('/anomalies'+(selectedTask.value?'?task_id='+selectedTask.value:''))]);data.value=await api('/analysis'+(selectedTask.value?'?task_id='+selectedTask.value:''))},{clearError:!background});loading.value=false}
const dual= computed(()=>data.value?.deployment.filter(row=>row['部署情况']==='双栈').length||0)
const active=computed(()=>tasks.value.find(task=>['running','stopping'].includes(task.status)))
let timer
onMounted(()=>{load();timer=setInterval(()=>{if(tasks.value.some(t=>['running','stopping'].includes(t.status)))load({background:true})},5000)})
onBeforeUnmount(()=>clearInterval(timer))
</script>
<template>
 <div class="page-heading"><div><h1>双栈网络测量总览</h1><p>查看 IPv4 和 IPv6 的可达性、耗时及实验进度。</p></div><button class="primary" @click="emit('navigate','tasks','new')">创建实验 <ArrowUpRight :size="17"/></button></div>
 <div class="scope-bar"><div><span class="status-dot"></span><strong>实验范围</strong><select aria-label="总览实验范围" v-model="selectedTask" @change="load"><option value="">全部历史实验</option><option v-for="task in tasks" :value="task.id">{{task.name}}</option></select></div><button class="text-button" @click="load" :disabled="loading"><RefreshCw :size="15"/>刷新数据</button></div>
 <section v-if="loading&&!data" class="panel empty" role="status">正在加载测量结果…</section>
 <div v-if="data" class="metric-grid">
  <article class="metric-card"><div class="metric-label">历史已测域名 <Globe2 :size="18"/></div><strong>{{data.sites}}<span>个</span></strong><small>当前范围共 {{selectedTask?1:tasks.length}} 个实验，已测域名按域名去重。</small></article>
  <article class="metric-card"><div class="metric-label">有双栈地址的网站 <Radio :size="18"/></div><strong>{{dual}}<span>/ {{data.sites}}</span></strong><small>系统按所选实验中各域名最新的 DNS 结果统计。</small></article>
  <article class="metric-card"><div class="metric-label">首次请求数 <Telescope :size="18"/></div><strong>{{fmt(data.requests,0)}}<span>次</span></strong><small>{{fmt(data.count,0)}} 条首次测量记录；没有地址时不会发起请求。</small></article>
  <article class="metric-card dark"><div class="metric-label">双栈成功配对 <Layers3 :size="18"/></div><strong>{{fmt(data.pairs.length,0)}}<span>对</span></strong><small>同一域名在同一轮中，两种协议均访问成功。</small></article>
 </div>
 <div v-if="active" class="running-strip"><div><span class="pulse"></span><strong>{{active.name}}</strong><span class="muted">第 {{active.current_round}} / {{active.settings.rounds}} 轮</span></div><div class="progress-track"><i :style="{width:active.progress+'%'}"></i></div><b>{{active.progress}}%</b><button class="text-button" @click="emit('navigate','tasks',active.id)">查看进度 <ArrowRight :size="15"/></button></div>
 <div v-if="data" class="two-columns charts-row">
  <section class="panel"><div class="section-head"><div><h2>各阶段成功率</h2><p>这里只统计同一轮同时返回 IPv4 和 IPv6 地址的域名。</p></div><span class="tag">{{data.comparable_summary[0]?.['请求数']||0}} 对测量结果</span></div><Chart v-if="data.comparable_summary.length" :option="successOption(data.comparable_summary)"/><div v-else class="empty">暂无双栈测量结果。</div><div class="panel-note">访问成功：传输完成，且 HTTP 状态码为 200–399。</div></section>
  <section class="panel"><div class="section-head"><div><h2>排名范围与双栈部署</h2><p>同一域名有多次测量时，按最近一次测量记录中的排名分组。</p></div><button class="text-button" @click="emit('navigate','datasets')">数据集 <ArrowUpRight :size="16"/></button></div><Chart v-if="data.rank_groups.length" :option="rankGroupOption(data.rank_groups)"/><div v-else class="empty">暂无 DNS 测量结果。</div><div class="panel-note">历史实验未关联榜单时，域名会归入“未记录排名”。</div></section>
 </div>
 <section class="panel"><div class="section-head"><div><h2>可用数据集</h2><p>每份榜单单独保留版本信息，创建实验时可以选择前 N 名域名。</p></div><button class="text-button" @click="emit('navigate','datasets')">管理数据集 <ArrowRight :size="15"/></button></div><div v-if="!datasets.some(item=>item.status==='completed'&&!item.archived)" class="empty">还没有可用的数据集。请先导入 Tranco 榜单或上传文件。</div><button v-for="item in datasets.filter(item=>item.status==='completed'&&!item.archived).slice(0,3)" class="list-row" @click="emit('navigate','datasets',item.id)"><span class="grow"><strong>{{item.name}}</strong><small>列表编号：{{item.list_id||'未提供'}} · 日期：{{item.list_date||'未提供'}}</small></span><b>{{fmt(item.count,0)}} 个域名</b><ArrowRight :size="15"/></button></section>
 <div v-if="data" class="two-columns lower-row"><section class="panel"><div class="section-head"><h2>最近实验</h2><button class="text-button" @click="emit('navigate','tasks')">全部实验 <ArrowRight :size="15"/></button></div><div v-if="!tasks.length" class="empty">还没有实验任务</div><button class="list-row" v-for="task in tasks.slice(0,5)" @click="emit('navigate','tasks',task.id)"><span class="task-icon"><Layers3 :size="19"/></span><span class="grow"><strong>{{task.name}}</strong><small>{{task.target_count}} 个域名 · {{task.settings.rounds}} 轮 · {{date(task.created_at)}}</small></span><span class="badge" :class="task.status">{{statusNames[task.status]}}</span><ArrowRight :size="15"/></button></section>
 <section class="panel"><div class="section-head"><h2>近期异常</h2><span class="tag">{{anomalies.length}} 条</span></div><div v-if="!anomalies.length" class="empty"><span class="empty-icon">✓</span><h3>暂无异常</h3><p>访问失败、双栈结果不同或耗时明显增加时，会在这里显示。</p></div><button v-for="item in anomalies.slice(0,4)" class="list-row" @click="emit('navigate','anomalies')"><span class="alert-mark">!</span><span class="grow"><strong>{{item.title}}</strong><small>{{item.domain}} · {{item.protocol}}</small></span><small>{{date(item.measured_at).split(' ')[1]}}</small></button></section></div>
</template>
