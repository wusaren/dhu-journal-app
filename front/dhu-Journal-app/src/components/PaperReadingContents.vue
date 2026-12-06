<template>
  <section class="contents" aria-label="原论文目录">
    <h3>原论文目录</h3>
    <template v-if="chapters.length">
      <div v-for="chapter in chapters" :key="chapter.number" class="chapter">
        <details v-if="chapter.sections.length">
          <summary><span class="chapter-number">第 {{ chapter.number }} 章</span><strong>{{ chapter.title }}</strong><small>{{ chapter.sections.length }} 项</small></summary>
          <el-button v-if="chapter.citation_id" text :icon="Reading" @click="emit('source', chapter.citation_id)">查看本章原文</el-button>
          <ol><li v-for="row in chapter.sections" :key="row.number + row.title" :class="{ nested: row.number.split('.').length > 2 }">
            <span class="entry"><span>{{ row.number }}</span> {{ row.title }}</span>
            <el-button v-if="row.citation_id" text :icon="View" :aria-label="`查看「${row.number} ${row.title}」原文`" @click="emit('source', row.citation_id)">第 {{ row.page }} 页</el-button>
          </li></ol>
        </details>
        <div v-else class="standalone"><span class="chapter-number">第 {{ chapter.number }} 章</span><strong>{{ chapter.title }}</strong>
          <el-button v-if="chapter.citation_id" text :icon="View" :aria-label="`查看「${chapter.title}」原文`" @click="emit('source', chapter.citation_id)">第 {{ chapter.page }} 页</el-button>
        </div>
      </div>
    </template>
    <p v-else-if="!guide.contents" role="status">目录数据尚未加载，请更新后端服务后重新打开。</p>
    <p v-else role="status">未能从这篇论文中确认原目录。</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { Reading, View } from '@element-plus/icons-vue'
import type { PaperWritingGuide } from '@/api/paperReferenceService'
const props = defineProps<{ guide: PaperWritingGuide }>()
const emit = defineEmits<{ source: [id: string] }>()
const chapters = computed(() => props.guide.contents || [])
</script>

<style scoped>
.contents { min-width: 0; color: #2e4148; }
h3 { margin: 14px 0 8px; font-size: 15px; }
.chapter { border-bottom: 1px solid #e2e8ea; }
summary, .standalone { padding: 12px 0; font-size: 15px; line-height: 1.6; }
summary { cursor: pointer; }
summary::marker { color: #658078; }
.chapter-number, .entry > span { margin-right: 8px; color: #56716a; font-variant-numeric: tabular-nums; }
small { margin-left: 8px; white-space: nowrap; color: #637078; }
ol { list-style: none; padding: 0; margin: 0 0 8px; }
li, .standalone { display: flex; align-items: baseline; gap: 6px; }
li { padding: 5px 0 5px 16px; }
li.nested { padding-left: 32px; font-size: 13px; }
.entry, .standalone strong { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.el-button { flex: none; font-size: 12px; height: auto; padding: 4px; }
</style>
