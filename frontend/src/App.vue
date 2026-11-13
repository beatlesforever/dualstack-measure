<script setup>
import {ref,onMounted,onBeforeUnmount} from 'vue'
import {Activity,LayoutDashboard,Database,FlaskConical,ChartNoAxesCombined,TriangleAlert,Settings2,ArrowUpRight,Menu} from 'lucide-vue-next'
import {api,action,notice,failure} from './api'
import Overview from './pages/Overview.vue'
import Datasets from './pages/Datasets.vue'
import Tasks from './pages/Tasks.vue'
import Analysis from './pages/Analysis.vue'
import SiteDetail from './pages/SiteDetail.vue'
import Anomalies from './pages/Anomalies.vue'
import Settings from './pages/Settings.vue'
const navigation=[['overview','测量总览',LayoutDashboard],['datasets','数据集管理',Database],['tasks','实验任务',FlaskConical],['analysis','结果分析',ChartNoAxesCombined],['anomalies','异常中心',TriangleAlert],['settings','实验设置',Settings2]]
const page=ref(location.hash.slice(1).split('/')[0]||'overview')
const selected=ref(location.hash.slice(1).split('/')[1]||null)
const sidebar=ref(false)
const running=ref(0)
const version=ref('连接中')
const pages={overview:Overview,datasets:Datasets,tasks:Tasks,analysis:Analysis,site:SiteDetail,anomalies:Anomalies,settings:Settings}
function navigate(name,id=null){page.value=name;selected.value=id;location.hash=name+(id?'/'+id:'');sidebar.value=false}
function hashChanged(){const [name,id]=location.hash.slice(1).split('/');page.value=pages[name]?name:'overview';selected.value=id||null}
let timer
onMounted(async()=>{window.addEventListener('hashchange',hashChanged);await action(async()=>{const health=await api('/health');version.value=health.version});const refresh=async()=>{const tasks=await api('/tasks');running.value=tasks.filter(task=>['running','stopping'].includes(task.status)).length};await action(refresh);timer=setInterval(()=>action(refresh,{clearError:false}),8000)})
onBeforeUnmount(()=>{clearInterval(timer);window.removeEventListener('hashchange',hashChanged)})
</script>
<template>
<div class="app-shell">
 <aside class="sidebar" :class="{open:sidebar}">
  <a class="brand" href="#overview" @click.prevent="navigate('overview')"><span class="brand-icon"><Activity :size="24"/></span><span>双栈测量<small>IPv4 / IPv6 测量平台</small></span></a>
  <div class="nav-label">测量平台</div>
  <nav><button v-for="[key,label,icon] in navigation" :key="key" :class="{active:page===key||(key==='datasets'&&page==='site')}" @click="navigate(key)"><component :is="icon" :size="19"/><span>{{label}}</span><span v-if="key==='tasks'&&running" class="nav-count">{{running}}</span></button></nav>
  <div class="sidebar-bottom"><div class="connection"><span class="status-dot"></span>本机测量</div><p>IPv4 / IPv6 网络测量</p><small>平台 {{version}} · 数据保存在本机</small></div>
 </aside>
 <div v-if="sidebar" class="sidebar-shade" @click="sidebar=false"></div>
 <div class="workspace"><header class="topbar"><div><button class="mobile-menu icon-button" aria-label="打开导航" @click="sidebar=true"><Menu :size="21"/></button><span class="muted">测量平台</span><span class="crumb">/</span><strong>{{page==='site'?'域名详情':navigation.find(item=>item[0]===page)?.[1]}}</strong></div><div class="top-actions"><span class="live-label"><span class="status-dot"></span>{{running?'测量进行中':'服务运行中'}}</span><button class="text-button" @click="navigate('tasks','new')">新建实验 <ArrowUpRight :size="15"/></button></div></header>
 <main><div v-if="failure" class="error-banner" role="alert"><span>{{failure}}</span><button class="icon-button" aria-label="关闭错误提示" @click="failure=''">✕</button></div><component :is="pages[page]||Overview" :key="page" :selected="selected" @navigate="navigate"/></main>
 <footer>双栈网络可达性与性能测量平台 <span>HTTPS · HTTP/1.1 · 北京时间</span></footer></div>
 <div v-if="notice" class="toast" role="status">✓ {{notice}}</div>
</div>
</template>
