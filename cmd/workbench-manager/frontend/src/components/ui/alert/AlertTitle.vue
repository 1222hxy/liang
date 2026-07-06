<script setup>
import { cn } from '../../../lib/utils'

const props = defineProps({
  class: { type: null, default: '' },
})
</script>

<template>
  <h5 :class="cn('ui-alert-title', props.class)">
    <slot />
  </h5>
</template>
