/**
 * Markdown 安全渲染：
 * - markdown-it 关闭 raw HTML（html: false），原始 HTML 全部转义；
 * - 默认 linkify 仅生成 http(s)/mailto 链接，并给外链加 target=_blank rel=noopener noreferrer；
 * - 再做一层 DOMPurify 消毒（纵深防御，防未来配置变更引入 XSS）。
 */
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'

const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
  typographer: false,
})

const defaultLinkOpen = md.renderer.rules.link_open
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  const token = tokens[idx]
  if (token) {
    token.attrSet('target', '_blank')
    token.attrSet('rel', 'noopener noreferrer nofollow')
  }
  if (defaultLinkOpen) return defaultLinkOpen(tokens, idx, options, env, self)
  return self.renderToken(tokens, idx, options)
}

export function renderMarkdown(text: string): string {
  if (!text) return ''
  const rawHtml = md.render(text)
  try {
    return DOMPurify.sanitize(rawHtml, {
      USE_PROFILES: { html: true },
      ADD_ATTR: ['target'],
    })
  } catch {
    // 无 DOM 环境（如单测 Node）下 DOMPurify 不可用时，markdown-it(html:false) 的输出已转义原始 HTML。
    return rawHtml
  }
}
