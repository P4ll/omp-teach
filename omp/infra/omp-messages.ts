// Provider errors can contain request bodies and credentials. Only relay known categories.
export function providerError(message = '') {
  if (/\b429\b|rate.?limit|quota|usage limit/i.test(message)) return 'Исчерпан лимит провайдера. Повторите вопрос позже.'
  if (/\b40[13]\b|unauthori[sz]ed|authentication|api.?key/i.test(message)) return 'Провайдер отклонил авторизацию. Проверьте вход в OMP.'
  if (/timeout|timed out|ETIMEDOUT/i.test(message)) return 'Провайдер не ответил вовремя. Повторите вопрос.'
  if (/\b5\d\d\b|ECONN|ENOTFOUND|network|unavailable|overloaded/i.test(message)) return 'Провайдер недоступен. Проверьте соединение и повторите вопрос.'
  if (/context length|context window|too many tokens/i.test(message)) return 'Превышен размер контекста. Сократите беседу в OMP.'
  return 'Ошибка провайдера. Подробности в OMP.'
}

export const result = (text: string) => ({ content: [{ type: 'text' as const, text }], details: {} })
export const label = (text: string) => ({ render: () => [text] })
