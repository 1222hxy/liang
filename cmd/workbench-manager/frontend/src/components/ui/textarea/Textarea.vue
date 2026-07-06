<script setup>
import { cn } from '../../../lib/utils'

const model = defineModel({ type: String, default: '' })
const props = defineProps({
  class: { type: null, default: '' },
})
</script>

<template>
  <textarea v-model="model" :class="cn('ui-textarea', props.class)" />
</template>
