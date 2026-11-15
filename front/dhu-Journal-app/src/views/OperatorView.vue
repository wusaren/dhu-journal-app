<template>
  <BatchDetectionWorkspace :embedded="embedded" :view="view" @busy="emit('busy', $event)" @history="emit('history')" @new-batch="emit('newBatch')" />
</template>

<script setup lang="ts">
import BatchDetectionWorkspace from '@/components/BatchDetectionWorkspace.vue'

withDefaults(defineProps<{ embedded?: boolean; view?: 'batch' | 'history' | 'all' }>(), { view: 'all' })
const emit = defineEmits<{ busy: [value: boolean]; history: []; newBatch: [] }>()
</script>
