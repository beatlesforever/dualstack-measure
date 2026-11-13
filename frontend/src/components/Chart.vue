<script setup>
import {onMounted, onBeforeUnmount, ref, watch} from 'vue'
import * as echarts from 'echarts'
const props = defineProps({option:Object, height:{type:Number,default:300}})
const element=ref(null)
let chart, observer
onMounted(() => {
  chart=echarts.init(element.value, null, {renderer:'svg'})
  chart.setOption(props.option)
  observer=new ResizeObserver(() => chart.resize())
  observer.observe(element.value)
})
watch(() => props.option, value => chart?.setOption(value,true),{deep:true})
onBeforeUnmount(() => {observer?.disconnect();chart?.dispose()})
</script>
<template><div ref="element" class="chart" :style="{height:height+'px'}" role="img" :aria-label="option.title?.text || '测量结果图表'"></div></template>
