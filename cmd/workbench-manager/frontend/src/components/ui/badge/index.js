import { cva } from 'class-variance-authority'

export { default as Badge } from './Badge.vue'

export const badgeVariants = cva('ui-badge', {
  variants: {
    variant: {
      default: 'ui-badge-default',
      secondary: 'ui-badge-secondary',
      destructive: 'ui-badge-destructive',
      outline: 'ui-badge-outline',
      success: 'ui-badge-success',
      warning: 'ui-badge-warning',
    },
  },
  defaultVariants: {
    variant: 'default',
  },
})
