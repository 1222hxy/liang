<script setup>
import { cn } from '../../../lib/utils'

const props = defineProps({
  class: { type: null, default: '' },
})
</script>

<template>
  <div :class="cn('ui-card-header', props.class)">
    <slot />
  </div>
</template>
