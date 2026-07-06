<script setup>
import { cn } from '../../../lib/utils'

const props = defineProps({
  class: { type: null, default: '' },
})
</script>

<template>
  <h2 :class="cn('ui-card-title', props.class)">
    <slot />
  </h2>
</template>
