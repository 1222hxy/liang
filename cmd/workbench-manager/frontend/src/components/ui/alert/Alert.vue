<script setup>
import { cn } from '../../../lib/utils'

const props = defineProps({
  variant: { type: String, default: 'default' },
  class: { type: null, default: '' },
})
</script>

<template>
  <div :class="cn('ui-alert', variant === 'destructive' && 'ui-alert-destructive', props.class)">
    <slot />
  </div>
</template>
