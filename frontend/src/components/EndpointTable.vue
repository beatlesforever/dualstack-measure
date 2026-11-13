<script setup>
import {ref} from 'vue'
defineProps({rows:Array})
const limit=ref(25)
</script>
<template><div class="table-wrap"><table><thead><tr><th>域名</th><th>协议</th><th>测量地址</th><th>首次请求数</th><th>首次成功数</th><th>最终成功数</th><th>追加重试数</th></tr></thead><tbody><tr v-for="row in rows.slice(0,limit)"><td>{{row.domain}}</td><td>{{row.protocol}}</td><td class="mono">{{row.address}}</td><td>{{row.requests}}</td><td>{{row.first_successes}}</td><td>{{row.final_successes}}</td><td>{{row.retry_attempts}}</td></tr></tbody></table></div><button v-if="limit<rows.length" class="secondary load-more" @click="limit+=50">加载更多 · 共 {{rows.length}} 组地址</button><div v-if="!rows.length" class="empty">暂无请求记录</div></template>
