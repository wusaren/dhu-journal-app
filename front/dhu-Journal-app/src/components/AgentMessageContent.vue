<template>
  <div class="message-content" v-html="rendered" />
</template>

<script setup lang="ts">
import { computed } from 'vue'
import MarkdownIt from 'markdown-it'

const props = defineProps<{ text: string; chapterHeadings?: string[] }>()
const markdown = new MarkdownIt({ html: false, breaks: true, linkify: false, typographer: false })
// Model output must not execute HTML or fetch remote images.
markdown.disable('image')
markdown.validateLink = url => /^(https?:|mailto:)/i.test(url)
markdown.renderer.rules.link_open = (tokens, index, options, _env, renderer) => {
  tokens[index]?.attrSet('target', '_blank')
  tokens[index]?.attrSet('rel', 'noopener noreferrer')
  return renderer.renderToken(tokens, index, options)
}
const renderText = markdown.renderer.rules.text
markdown.renderer.rules.text = (tokens, index, options, env, renderer) => {
  const token = tokens[index]!
  const text = renderText ? renderText(tokens, index, options, env, renderer) : markdown.utils.escapeHtml(token.content)
  return index === 0 && env?.chapterHeadings?.has(token.content)
    ? `<strong class="reading-chapter">${text}</strong>` : text
}
const rendered = computed(() => markdown.render(props.text, { chapterHeadings: new Set(props.chapterHeadings) }))
</script>

<style scoped>
.message-content { font-size: 15px; line-height: 1.7; color: #293943; overflow-wrap: anywhere; min-width: 0; }
.message-content :deep(p) { margin: 0 0 10px; }
.message-content :deep(p:last-child) { margin-bottom: 0; }
.message-content :deep(.reading-chapter) { font-weight: 650; color: #303f48; }
.message-content :deep(h1), .message-content :deep(h2), .message-content :deep(h3),
.message-content :deep(h4), .message-content :deep(h5), .message-content :deep(h6) {
  font-size: 14px; line-height: 1.6; margin: 16px 0 6px; font-weight: 600;
}
.message-content :deep(ul), .message-content :deep(ol) { padding-left: 20px; margin: 6px 0 12px; }
.message-content :deep(li) { margin: 4px 0; }
.message-content :deep(code) { font-size: 12px; background: #f1f3f5; color: #344054; padding: 1px 4px; border-radius: 3px; white-space: break-spaces; }
.message-content :deep(pre) { max-width: 100%; overflow-x: auto; padding: 10px; background: #f1f3f5; border-radius: 6px; }
.message-content :deep(pre code) { padding: 0; white-space: pre; }
.message-content :deep(blockquote) { border-left: 2px solid #ccd5d9; padding-left: 10px; margin: 10px 0; color: #667085; }
.message-content :deep(table) { display: block; max-width: 100%; overflow-x: auto; border-collapse: collapse; margin: 10px 0; }
.message-content :deep(th), .message-content :deep(td) { padding: 6px 8px; border: 1px solid #e4e7ec; font-size: 12px; }
.message-content :deep(a) { color: #176b7c; text-decoration: underline; }
</style>
