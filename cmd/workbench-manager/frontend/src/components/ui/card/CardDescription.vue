<script setup>
import { cn } from '../../../lib/utils'

const props = defineProps({
  class: { type: null, default: '' },
})
</script>

<template>
  <p :class="cn('ui-card-description', props.class)">
    <slot />
  </p>
</template>
