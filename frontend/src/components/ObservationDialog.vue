<script setup>
import {ref,computed,watch} from 'vue'
import {duration,dnsNames,api,action,date,fmt,outcomeNames} from '../api'
const props=defineProps({record:Object})
const evidence=ref(null)
const record=computed(()=>props.record?(evidence.value||props.record):null)
watch(()=>props.record,async value=>{evidence.value=null;if(value){const result=await action(()=>api('/observations/'+value.id));if(props.record?.id===value.id)evidence.value=result}})
defineEmits(['close'])
</script>
<template>
<div v-if="record" class="modal-backdrop" @click.self="$emit('close')"><section class="dialog wide" role="dialog" aria-modal="true" aria-label="测量详情">
  <div class="section-head"><div><h2>测量详情</h2></div><button class="icon-button" aria-label="关闭测量详情" @click="$emit('close')">✕</button></div>
  <h3>{{record.domain}} <span class="badge" :class="record.protocol==='IPv4'?'teal':'purple'">{{record.protocol}}</span></h3>
  <p class="muted">{{date(record.measured_at)}} · 第 {{record.round_number}} 轮 · 地址 {{record.address_index+1}} · 第 {{record.attempt_number}} 次尝试</p>
  <p v-if="record.task_name" class="help">所属实验：{{record.task_name}}</p>
  <p v-if="record.dataset_id" class="help">数据集：{{record.dataset_name}}；列表编号：{{record.list_id||'未提供'}}；列表日期：{{record.list_date||'未提供'}}；原始排名：{{fmt(record.rank,0)}}。</p><div class="evidence-grid"><div><small>结果</small><strong>{{outcomeNames[record.outcome]}}</strong></div><div><small>HTTP 状态</small><strong>{{record.http_status || '未收到'}}</strong></div><div><small>测量地址</small><code>{{record.selected_ip || '未解析到地址'}}</code></div><div><small>实际连接地址</small><code>{{record.remote_ip || '未返回连接地址'}}</code></div></div>
  <div class="table-wrap"><table><thead><tr><th>阶段</th><th>完成状态</th><th>耗时</th></tr></thead><tbody>
  <tr><td>DNS 查询</td><td>{{dnsNames[record.dns_status]||record.dns_status}}</td><td>{{duration(record.dns_elapsed_ms)}}</td></tr>
  <tr><td>TCP 建连</td><td>{{record.tcp_connected?'已完成':'未完成'}}</td><td>{{duration(record.tcp_connect_ms)}}</td></tr>
  <tr><td>TLS 握手</td><td>{{record.tls_connected?'已完成':'未完成'}}</td><td>{{duration(record.tls_handshake_ms)}}</td></tr>
  <tr><td>首字节响应</td><td>{{record.response_received?'已收到响应':'未收到响应'}}</td><td>{{duration(record.ttfb_ms)}}</td></tr>
  <tr><td>数据传输</td><td>{{record.transfer_completed?'已完成':'未完成'}}</td><td>{{duration(record.request_total_ms)}}</td></tr>
  </tbody></table></div>
  <p v-if="record.error" class="error-box">{{record.error}}</p>
  <p v-if="record.environment?.probes" class="help">本次实验的网络检查：IPv4 {{record.environment.ipv4_observed?'收到参考网站响应':'未收到参考网站响应'}}；IPv6 {{record.environment.ipv6_observed?'收到参考网站响应':'未收到参考网站响应'}}。此处为参考网站的检查结果。</p>
  <details><summary>解析地址与原始计时数据</summary><pre>{{record.dns_addresses_json}}
{{record.curl_raw_json ? JSON.stringify(JSON.parse(record.curl_raw_json),null,2) : '未发起 HTTP 请求'}}</pre></details>
</section></div>
</template>
